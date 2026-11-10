"""ops.py — исполнение команд модуля route на хосте.

Образ таблицы транзита хранится в принятом состоянии; каждая команда правит
его и ставит таблицу заново одной операцией ядра (`table.render`). Старт core
ставит принятый образ до первой команды и возвращает в наборы назначений
наученные адреса; такт возвращает таблицу, если её снесли или правили
руками, и время от времени сохраняет наученное на диск.

Наученные адреса: набор назначений наполняет резолвер, и только отвечая на
пересланный запрос — из своего кэша он адрес в набор не кладёт. Потерянное
(перезагрузка, снос таблицы) вернулось бы лишь с истечением записей в кэшах
резолвера и устройств, а до того трафик шёл бы мимо шлюза. Поэтому состав
наборов назначений сохраняется на диск и возвращается при старте.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Callable, Final, Sequence

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.job.model import Started
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.core.route import legacy, table
from awgbot.core.route.gw import GwRoute
from awgbot.core.route.lists import Lists
from awgbot.core.route.lanmap import Lanmap
from awgbot.core.route.model import (SETS, DefaultRoute, DomainList, Facts, GwPolicy, LanEntry, LanPrefix, Members, PolicyResult,
                                     PolicyState, Probe, ProbeTarget, Rule, SetState, State)
from awgbot.core.route.policy import PolicyOps
from awgbot.core.route.probe import Probes
from awgbot.core.route.provision import Provision
from awgbot.core.route.table import Image, View
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Addr4, IfName, Net4

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "route.table"
APPLY_S: Final = timeouts.LOCAL_APPLY / 3       # программе — меньше класса операции: отказ успевает уйти ответом
READ_S: Final = timeouts.LOCAL_READ - 1.0
WORK_S: Final = timeouts.LOCAL_APPLY * 2 / 3 - 2.0   # правке под замком — две трети класса: треть ушла на ожидание замка
UNHOOK_S: Final = timeouts.LOCAL_APPLY / 4           # снятию прежних переходов при выключении маркировки
LEARNED_EVERY_S: Final = 300.0                  # не чаще — снимок наученных адресов на диск
LEARNED_MAX_AGE_S: Final = 7 * 86400.0          # снимок старше — не возвращается: адреса за это время сменили хозяев
LEARNED_MAX: Final = 65536                      # адресов одного набора в снимке
LEARNED_TOTAL: Final = 262144                   # адресов в снимке всего: больше — самые большие наборы урезаются
LEARNED_BYTES: Final = 8 << 20                  # предел чтения снимка: с запасом над LEARNED_TOTAL адресов (≈4,5 МиБ)


class Route:
    def __init__(self, host: Host, desired: Desired, state: Path, *,
                 clock: Callable[[], float] = time.time, lists: Lists | None = None,
                 policy: PolicyOps | None = None, lanmap: Lanmap | None = None,
                 provision: Provision | None = None) -> None:
        self._provision: Final = provision          # развёртывание обвязки заданием
        self._lists: Final = lists if lists is not None else Lists(host, desired)   # конфиг резолвера «домен → наборы»
        self._policy: Final = policy if policy is not None else PolicyOps(host, desired)   # правила и маршруты таблиц
        self._lanmap: Final = lanmap if lanmap is not None else Lanmap(host, desired)      # адреса в туннеле
        self._probes: Final = Probes(host, resolver_unit=self._lists.unit)                 # зонды и факты обвязки
        self._gw: Final = GwRoute(host)                                                    # маршруты шлюза
        self._host: Final = host
        self._desired: Final = desired
        self._learned: Final = state / "route-learned.json"
        self._clock: Final = clock
        self._lock: Final = Gate("route")           # образ правится и ставится одним шагом
        self._sweeping: Final = threading.Lock()    # уборка прежней обвязки — свой замок: команды её не ждут
        self._image: Image | None = None            # принятый образ (читается с диска один раз)
        self._saved_at = 0.0
        self._legacy_done = False                   # прежняя обвязка iptables и ipset этой жизнью процесса снята
        self._old: dict[str, list[str]] | None = None   # наученное прежними наборами ipset: читается один раз

    # ── команды ──────────────────────────────────────────────────────────────
    def dst_ensure(self, name: str) -> bool:
        _named(name)
        # новый набор наполняется тем же шагом: наученное прежней обвязкой и снимком
        return self._edit(lambda image: image.with_dst(name), fresh=(name,))

    def src_put(self, name: str, addrs: tuple[Addr4, ...]) -> bool:
        _named(name)
        return self._edit(lambda image: image.with_src(name, addrs))

    def set_del(self, name: str) -> bool:
        _named(name)

        def drop(image: Image) -> Image:
            if image.uses(name):
                raise invalid("name", "in_use")
            return image.without(name)
        return self._edit(drop)

    def rules_put(self, rules: tuple[Rule, ...], mark: int) -> bool:
        for rule in rules:
            _named(rule.src)
            _named(rule.dst)
        return self._edit(lambda image: image.with_rules([(r.src, r.dst) for r in rules], mark))

    def hooks_put(self, subnets: tuple[Net4, ...]) -> bool:
        changed, until = self._edit_until(lambda image: image.with_hooks(subnets))
        if not subnets:
            self._unhook_legacy(until)              # выключение: прежние переходы тоже обязаны перестать метить
        # включение: прежнюю обвязку снимает такт (`_check_table`), когда маркировка стоит в новой
        # таблице, — её уборка не ограничена по числу вызовов, а у команды класс «применение»
        return changed

    def clamp_add(self, link: IfName) -> bool:
        return self._edit(lambda image: image.with_clamp(link))

    def domains_put(self, lists: tuple[DomainList, ...]) -> bool:
        return self._lists.put(lists)

    def rule_put(self, table: int, mark: int) -> PolicyResult:
        return self._policy.rule_put(table, mark)

    def active_put(self, table: int, link: IfName) -> PolicyResult:
        return self._policy.active_put(table, link)

    def slot_put(self, table: int, slot: int, link: IfName, via: Addr4 | None) -> PolicyResult:
        return self._policy.slot_put(table, slot, link, via)

    def slot_drop(self, table: int, slot: int) -> PolicyResult:
        return self._policy.slot_drop(table, slot)

    def rfpeer_put(self, table: int, peer4: Addr4 | None) -> PolicyResult:
        return self._policy.rfpeer_put(table, peer4)

    def policy_state(self) -> PolicyState:
        return self._policy.policy_state()

    def lanmap_put(self, entries: tuple[LanEntry, ...], space: Net4, prefixes: tuple[LanPrefix, ...]) -> bool:
        return self._lanmap.put(entries, space, prefixes)

    def lanmap_present(self) -> bool:
        return self._lanmap.present()

    def probe(self, targets: tuple[ProbeTarget, ...], timeout: int, mark: int) -> Probe:
        return self._probes.probe(targets, timeout, mark)

    def ping(self, addr: Addr4, count: int, timeout: int) -> int | None:
        return self._probes.ping(addr, count, timeout)

    def facts(self, link: IfName | None, subnets: tuple[Net4, ...]) -> Facts:
        return self._probes.facts(link, subnets)

    def default_route(self) -> DefaultRoute:
        return self._gw.default_route()

    def default_devs(self) -> tuple[IfName, ...]:
        return self._gw.default_devs()

    def link_routes(self, dev: IfName) -> tuple[Net4, ...]:
        return self._gw.link_routes(dev)

    def gw_policy(self, table: int, mark: int, uplink: IfName) -> GwPolicy:
        return self._gw.gw_policy(table, mark, uplink)

    def gw_policy_put(self, table: int, mark: int, uplink: IfName) -> GwPolicy:
        return self._gw.gw_policy_put(table, mark, uplink)

    def state(self) -> State:
        view = self._view()
        if view is None:
            return State(False, (), 0, (), ())
        image = self._accepted()
        sets = tuple(SetState(name, len(members), name not in image.src) for name, members in sorted(view.sets.items()))
        return State(True, sets, view.rules, tuple(Net4(n) for n in view.hooks), tuple(IfName(c) for c in view.clamps))

    def members(self, names: tuple[str, ...]) -> tuple[Members, ...]:
        view = self._view()
        if view is None:
            return ()
        return tuple(Members(name, tuple(Addr4(a) for a in view.sets[name])) for name in names if name in view.sets)

    def provision(self) -> Started:
        if self._provision is None:                 # собран без реестра заданий: развёртывать нечем
            raise ApiError("unavailable", {"why": "jobs"})
        return self._provision.start()

    # ── старт, такт, остановка ───────────────────────────────────────────────
    def restore(self) -> None:
        """Старт core: принятая таблица — в ядро, наученные адреса — в наборы,
        правила и маршруты политики — заново."""
        with self._lock:
            image = self._accepted()
            if image != Image():                    # транзита на этом хосте нет — таблицу не ставим
                self._apply(image, self._view())
                self._warm(image.dst)
        self._policy.restore()
        self._lanmap.restore()

    def check(self) -> None:
        """Такт: ядро разошлось с образом — вернуть; наученное — на диск;
        политика — недостающее поставить."""
        self._check_table()
        self._policy.check()
        self._lanmap.check()

    def _check_table(self) -> None:
        with self._lock.idle() as free:
            if not free:
                return                              # таблица у команды — сверка следующим кругом
            image = self._accepted()
            if image == Image():
                return
            view = self._view()
            if view is None or view.differs(image):
                log.warning("таблица транзита в ядре разошлась с принятой — возвращаю")
                self._apply(image, view)
                # набор назначений, которого в ядре не было (снесли таблицу или его одного), встал пустым —
                # наученное в него с диска
                self._warm([n for n in image.dst if view is None or n not in view.sets])
                return
            if self._clock() - self._saved_at >= LEARNED_EVERY_S:
                self._save(image, view)
        if not self._legacy_done:
            self._sweep_legacy()                    # маркировка стоит — прежняя обвязка больше не нужна

    def stop(self) -> None:
        """Остановка core: наученные адреса — на диск."""
        with self._lock:
            image = self._accepted()
            view = self._view() if image != Image() else None
            if view is not None:
                self._save(image, view)

    # ── образ ────────────────────────────────────────────────────────────────
    def _accepted(self) -> Image:
        if self._image is None:
            held = self._desired.get(RESOURCE)
            try:
                self._image = Image() if held is None else Image.of(held.body)
            except ValueError:
                log.error("принятый образ таблицы транзита не читается — считаю, что его нет")
                self._image = Image()
        return self._image

    def _edit(self, change: Callable[[Image], Image], fresh: Sequence[str] = ()) -> bool:
        return self._edit_until(change, fresh)[0]

    def _edit_until(self, change: Callable[[Image], Image], fresh: Sequence[str] = ()) -> tuple[bool, float]:
        """Правка образа и его постановка одним шагом под замком. Работа делит
        срок `WORK_S`: чтение таблицы, постановка, возврат наученного в наборы
        (`fresh` — наборы, которые команда только что завела). Ответ — «менялось»
        и конец этого срока: в него же обязано уложиться то, что команда делает
        после правки (снятие прежних переходов при выключении)."""
        with self._lock:
            deadline = self._clock() + WORK_S
            before = self._accepted()
            after = change(before)
            if after == before:
                return False, deadline
            why = after.problem()
            if why is not None:
                raise invalid("rules", why)
            if len(after.dst) + len(after.src) > SETS and len(after.dst) + len(after.src) > len(before.dst) + len(before.src):
                raise ApiError("limit", {"why": "sets", "max": SETS})   # образ, текст операции и ответ состояния растут с числом наборов
            held = self._desired.get(RESOURCE)
            view = self._view()
            self._desired.put(RESOURCE, after.body(), (held.gen if held is not None else 0) + 1,
                              lambda _held: self._apply(after, view))
            self._image = after
            # наборы назначений, которых в ядре не было, встали пустыми — наученное в них. Новый
            # набор (команда его только что завела) наполняет вызывающий: `dst_ensure`
            lost = [n for n in before.dst if n in after.dst and (view is None or n not in view.sets)]
            warm = [*lost, *(n for n in fresh if n not in lost)]
            if warm:
                self._warm(warm, deadline)
            return True, deadline

    # ── хост ─────────────────────────────────────────────────────────────────
    def _view(self) -> View | None:
        done = self._host.run(["nft", "-j", "list", "table", table.FAMILY, table.TABLE], timeout=READ_S, ok=(0, 1))
        if done.code != 0:
            return None
        try:
            return table.parse(done.out)
        except ValueError:
            raise ApiError("failed", {"cmd": "nft", "why": "output"}) from None

    def _apply(self, image: Image, view: View | None) -> None:
        text = table.render(image, have=view.sets if view is not None else ())
        self._host.run(["nft", "-f", "-"], timeout=APPLY_S, stdin=text.encode("ascii"))

    def _warm(self, names: Sequence[str], deadline: float | None = None) -> None:
        """Вернуть в наборы назначений наученное: снимок с диска и состав
        прежних наборов ipset с теми же именами (пока они стоят). Не вышло —
        строка в журнал: таблица на месте, наборы наполнит резолвер. `deadline` —
        срок команды (старт и такт идут без него): прежние наборы читаются, пока
        он позволяет, постановке остаётся остаток."""
        def left() -> float:
            return float("inf") if deadline is None else deadline - self._clock()
        try:
            found = self._load()
            if self._old is None and not self._legacy_done:
                self._old = legacy.old_sets(self._host, READ_S, left)
            for name, addrs in legacy.learned(self._old or {}, names).items():
                found[name] = sorted({*found.get(name, ()), *addrs})
            text = "".join(table.render_add(name, found[name][:LEARNED_MAX]) for name in names if found.get(name))
            if text:
                timeout = min(APPLY_S, left())
                if timeout < 1.0:
                    log.warning("наученные адреса транзита не возвращены: срок команды вышел — наборы научит резолвер")
                    return
                self._host.run(["nft", "-f", "-"], timeout=timeout, stdin=text.encode("ascii"))
                log.info("наученные адреса транзита возвращены в наборы: %d",
                         sum(len(found[name]) for name in names if found.get(name)))
        except (ApiError, OSError, ValueError) as e:
            log.warning("наученные адреса транзита не возвращены: %s", e)

    def _load(self) -> dict[str, list[str]]:
        """Снимок наученных адресов; нет, устарел или не читается — пусто."""
        try:
            body = json.loads(self._host.read(str(self._learned), limit=LEARNED_BYTES))
            if self._clock() - float(body["at"]) > LEARNED_MAX_AGE_S:
                return {}
            return {str(name): [str(a) for a in addrs] for name, addrs in body["sets"].items()
                    if table.is_name(str(name)) and isinstance(addrs, list)}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ApiError) as e:
            # молчать нельзя: без снимка транзит после перезагрузки «холодный», и узнать об этом больше неоткуда
            log.warning("снимок наученных адресов транзита не прочитан (%s) — наборы научит резолвер", type(e).__name__)
            return {}

    def _save(self, image: Image, view: View) -> None:
        sets = {name: list(view.sets.get(name, ()))[:LEARNED_MAX] for name in image.dst}
        total = sum(len(v) for v in sets.values())
        if total > LEARNED_TOTAL:                   # снимок обязан читаться обратно: урезаем самые большие наборы
            share = max(1, LEARNED_TOTAL // max(1, len(sets)))
            sets = {name: addrs[:share] for name, addrs in sets.items()}
            log.warning("наученных адресов транзита %d — в снимок идёт не больше %d на набор", total, share)
        try:
            data = json.dumps({"at": self._clock(), "sets": sets}, separators=(",", ":")).encode("ascii")
            self._host.write(str(self._learned), data, mode=0o600)
            self._saved_at = self._clock()
        except (OSError, ApiError) as e:
            log.warning("наученные адреса транзита не сохранены: %s", e)

    def _unhook_legacy(self, until: float) -> None:
        """Маркировку выключили (деградация: шлюз непроходим) — прежние переходы
        iptables тоже снимаются: иначе сразу после обновления они продолжали бы
        метить трафик в лежащий шлюз, а выключение для того и нужно, чтобы трафик
        пошёл обычным путём. Снять их безопасно всегда: маркировка выключена.
        Пока прежняя обвязка не убрана целиком — на каждое выключение. Вне замка
        таблицы (переходы iptables с ней не связаны) и в свой срок `UNHOOK_S`, но
        не дольше срока работы команды (`until`: правка могла его съесть):
        не уложились — строка в журнал, доберёт следующее выключение."""
        if self._legacy_done:
            return
        deadline = min(self._clock() + UNHOOK_S, until)
        try:
            legacy.unhook(self._host, READ_S, lambda: deadline - self._clock())
        except ApiError as e:
            log.warning("прежние переходы маркировки не сняты: %s %r", e.name, e.data)

    def _sweep_legacy(self) -> None:
        """Прежняя обвязка транзита (iptables, ipset) — прочь, раз за жизнь
        процесса и только когда маркировка СТОИТ в новой таблице в ядре: образ
        с включённой маркировкой ещё не значит, что ядро его приняло (после
        перезапуска старт мог не поставить таблицу — её вернёт такт). Ведёт её
        такт: под замком таблицы — только сверка, сама уборка (на хосте с дублями
        правил — минуты) идёт вне его под своим замком, команды её не ждут."""
        if self._legacy_done or not self._sweeping.acquire(blocking=False):
            return
        try:
            with self._lock.idle() as free:
                if not free:
                    return
                image = self._accepted()
                if not image.hooks:
                    return                       # маркировку не включали — ядро читать незачем (это каждый такт)
                view = self._view()
                if view is None or set(image.hooks) - set(view.hooks) or view.rules < len(image.rules):
                    return
                clamps = image.clamps
            legacy.sweep(self._host, clamps, READ_S)
            self._legacy_done = True
            self._old = None
        except ApiError as e:
            log.warning("прежняя обвязка транзита не снята: %s %r", e.name, e.data)   # попробуем следующим тактом
        finally:
            self._sweeping.release()


def _named(name: str) -> None:
    if not table.is_name(name):
        raise invalid("name", "shape")
