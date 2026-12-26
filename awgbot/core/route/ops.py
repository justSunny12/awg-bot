"""ops.py — исполнение команд модуля route на хосте.

Образ таблицы транзита хранится в принятом состоянии; каждая команда правит
его и ставит таблицу заново одной операцией ядра (`table.render`). Старт службы
хоста ставит принятый образ до первой команды и возвращает в наборы назначений
наученные адреса; такт возвращает таблицу, если её снесли или правили руками, и
время от времени сохраняет наученное.

Наученные адреса: набор назначений наполняет резолвер, и только отвечая на
пересланный запрос — из своего кэша он адрес в набор не кладёт. Потерянное
(перезагрузка, снос таблицы) вернулось бы лишь с истечением записей в кэшах
резолвера и устройств, а до того трафик шёл бы мимо шлюза. Поэтому состав
наборов назначений сохраняется на диск (в каталог состояния; сборка без каталога
держит снимок в памяти процесса) и возвращается при старте и при возврате таблицы.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any, Callable, Final, Sequence

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.job.model import JobId, Started
from awgbot.core.os.base import each
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.core.os.nftread import listed
from awgbot.core.route import table
from awgbot.core.route._res import FAMILY, TABLE
from awgbot.core.route.gw import GwRoute
from awgbot.core.route.hostenv import HostEnv
from awgbot.core.route.lanmap import Lanmap
from awgbot.core.route.lists import Lists
from awgbot.core.route.model import (SETS, DefaultRoute, DomainList, Facts, GwPolicy, HostParams, LanEntry, LanPrefix, Members,
                                     Net6, PolicyResult, PolicyState, Probe, ProbeTarget, Provisioned, Rule, SetName,
                                     SetSize, SetState, State)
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
LEARNED_EVERY_S: Final = 300.0                  # не чаще — снимок наученных адресов на диск
LEARNED_MAX_AGE_S: Final = 7 * 86400.0          # снимок старше — не возвращается: адреса за это время сменили хозяев
# тот же состав на диск не переписывается (снимок — мегабайты, такт снимка — раз в пять минут): живой процесс
# продлевает лишь момент `at`, и не реже раза в столько; остановка пишет снимок всегда
LEARNED_REFRESH_S: Final = 86400.0
LEARNED_MAX: Final = 65536                      # адресов одного набора в снимке
LEARNED_TOTAL: Final = 262144                   # адресов в снимке всего: больше — самые большие наборы урезаются
LEARNED_BYTES: Final = 8 << 20                  # предел чтения снимка: с запасом над LEARNED_TOTAL адресов (≈4,5 МиБ)
# названных наборов не больше — каждый читается своим `list set`; больше — одно чтение таблицы с элементами
# (наборы назначений держат до LEARNED_MAX адресов, и таблица целиком — дорогое чтение)
NAMED_READS: Final = 16


class Route:
    def __init__(self, host: Host, desired: Desired, *, learned: str | None, lists: Lists, provision: Provision,
                 hostenv: HostEnv, clock: Callable[[], float] = time.time) -> None:
        """`learned` — путь хоста снимка наученных адресов (`None` — снимок в памяти процесса);
        `lists` — конфиг резолвера «домен → наборы»; `provision` — развёртывание обвязки заданием;
        `hostenv` — значения обвязки хоста и файл окружения её юнита."""
        self._provision: Final = provision
        self._hostenv: Final = hostenv
        self._lists: Final = lists
        self._policy: Final = PolicyOps(host, desired)                                     # правила и маршруты таблиц
        self._lanmap: Final = Lanmap(host, desired)                                        # адреса в туннеле
        self._probes: Final = Probes(host, resolver_unit=lists.unit)                       # зонды и факты обвязки
        self._gw: Final = GwRoute(host)                                                    # маршруты шлюза
        self._host: Final = host
        self._desired: Final = desired
        self._learned: Final = learned
        self._kept: dict[str, Any] | None = None    # снимок в памяти процесса, когда пути нет
        self._clock: Final = clock
        self._lock: Final = Gate("route")           # образ правится и ставится одним шагом
        self._image: Image | None = None            # принятый образ (читается с диска один раз)
        self._saved_at = 0.0
        self._written: tuple[str, float] | None = None   # отпечаток состава и момент снимка, записанного этой жизнью
        self._returned = False                      # снимок наученного вернулся в наборы в этой жизни процесса

    # ── команды ──────────────────────────────────────────────────────────────
    def dst_ensure(self, name: SetName) -> bool:
        _named(name)
        # новый набор наполняется тем же шагом: наученное снимком
        return self._edit(lambda image: image.with_dst(name), fresh=(name,))

    def src_put(self, name: SetName, addrs: tuple[Addr4, ...]) -> bool:
        _named(name)
        return self._edit(lambda image: image.with_src(name, addrs))

    def set_del(self, name: SetName) -> bool:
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
        return self._edit(lambda image: image.with_hooks(subnets))

    def clamp_add(self, link: IfName) -> bool:
        return self._edit(lambda image: image.with_clamp(link))

    def domains_put(self, lists: tuple[DomainList, ...]) -> bool:
        return self._lists.put(lists)

    def rule_put(self, table: int, mark: int) -> PolicyResult:
        return self._policy.rule_put(table, mark)

    def active_put(self, table: int, link: IfName | None) -> PolicyResult:
        return self._policy.active_put(table, link)

    def slot_put(self, table: int, slot: int, link: IfName, via: Addr4 | None) -> PolicyResult:
        return self._policy.slot_put(table, slot, link, via)

    def slot_drop(self, table: int, slot: int) -> PolicyResult:
        return self._policy.slot_drop(table, slot)

    def lanmap_put(self, entries: tuple[LanEntry, ...], space: Net4, prefixes: tuple[LanPrefix, ...]) -> bool:
        return self._lanmap.put(entries, space, prefixes)

    def lanmap_present(self) -> bool:
        return self._lanmap.present()

    def probe(self, targets: tuple[ProbeTarget, ...], timeout: int, mark: int) -> Probe:
        return self._probes.probe(targets, timeout, mark)

    def facts(self, link: IfName | None, subnets: tuple[Net4, ...]) -> Facts:
        return self._probes.facts(link, subnets)

    def policy_state(self) -> PolicyState:
        return self._policy.policy_state()

    def default_route(self) -> DefaultRoute:
        return self._gw.default_route()

    def default_devs(self) -> tuple[IfName, ...]:
        return self._gw.default_devs()

    def link_routes(self, dev: IfName) -> tuple[Net4, ...]:
        return self._gw.link_routes(dev)

    def link_routes6(self, dev: IfName) -> tuple[Net6, ...]:
        return self._gw.link_routes6(dev)

    def gw_policy(self, table: int, mark: int, uplink: IfName) -> GwPolicy:
        return self._gw.gw_policy(table, mark, uplink)

    def gw_policy_put(self, table: int, mark: int, uplink: IfName) -> GwPolicy:
        return self._gw.gw_policy_put(table, mark, uplink)

    def state(self) -> State:
        view = self._view(elems=False)
        if view is None:
            return State(False, (), 0, (), ())
        image = self._accepted()
        sets = tuple(SetState(name, name not in image.src) for name in sorted(view.sets))
        return State(True, sets, view.rules, tuple(Net4(n) for n in view.hooks), tuple(IfName(c) for c in view.clamps))

    def members(self, names: tuple[SetName, ...]) -> tuple[Members, ...]:
        return tuple(Members(name, tuple(Addr4(a) for a in addrs)) for name, addrs in self._named(names))

    def sizes(self, names: tuple[SetName, ...]) -> tuple[SetSize, ...]:
        return tuple(SetSize(name, len(addrs)) for name, addrs in self._named(names))

    def host_put(self, params: HostParams) -> bool:
        return self._hostenv.put(params)

    def provision(self, keepalive: str) -> Started:
        return self._provision.start(keepalive)

    def provision_result(self, job: JobId) -> Provisioned:
        return self._provision.result(job)

    # ── старт, такт, остановка ───────────────────────────────────────────────
    def restore(self) -> None:
        """Старт службы хоста: принятая таблица — в ядро, наученные адреса — в наборы,
        правила и маршруты политики — заново, адреса в туннеле — заново. Отказ одной части
        не отменяет остальные (политика встаёт и при отказе таблицы); первый поднимается,
        когда отработали все."""
        each(self._restore_table, self._policy.restore, self._lanmap.restore)()

    def _restore_table(self) -> None:
        with self._lock:
            image = self._accepted()
            if image != Image():                    # транзита на этом хосте нет — таблицу не ставим
                self._apply(image, self._view(elems=False))
                self._returned = self._warm(image.dst)

    def check(self) -> None:
        """Такт: ядро разошлось с образом — вернуть; наученное — на диск; политика —
        недостающее поставить; таблицу адресов в туннеле, файл списков резолвера и файл окружения
        обвязки — вернуть, если их сняли или правили. Отказ одной части не отменяет остальные;
        первый поднимается, когда отработали все."""
        each(self._check_table, self._policy.check, self._lanmap.check, self._lists.check, self._hostenv.check)()

    def _check_table(self) -> None:
        with self._lock.idle() as free:
            if not free:
                return                              # таблица у команды — сверка следующим кругом
            image = self._accepted()
            if image == Image():
                return
            # строение — каждым тактом, без элементов (наборы назначений велики); состав наборов
            # устройств сверяется и наученное снимается — тактом снимка, одним чтением с элементами
            due = self._clock() - self._saved_at >= LEARNED_EVERY_S
            view = self._view(elems=due)
            if view is None or view.differs(image):
                log.warning("таблица транзита в ядре разошлась с принятой — возвращаю")
                self._apply(image, view)
                # набор назначений, которого в ядре не было (снесли таблицу или его одного), встал пустым —
                # наученное в него из снимка
                lost = [n for n in image.dst if view is None or n not in view.sets]
                if not self._warm(lost):
                    self._returned = False              # не вернулось — снимок бережёт `_covered`, как после старта
                elif set(lost) == set(image.dst):
                    self._returned = True               # снимок целиком вернулся в наборы
                return
            if due:
                self._save(image, view)

    def stop(self) -> None:
        """Остановка службы хоста: наученные адреса — на диск."""
        with self._lock:
            image = self._accepted()
            view = self._view(elems=True) if image != Image() else None
            if view is not None:
                self._save(image, view, stop=True)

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
        """Правка образа и его постановка одним шагом под замком. Работа делит
        срок `WORK_S`: чтение таблицы, постановка, возврат наученного в наборы
        (`fresh` — наборы, которые команда только что завела). Ответ — «менялось»."""
        with self._lock:
            deadline = self._clock() + WORK_S
            before = self._accepted()
            after = change(before)
            if after == before:
                return False
            if after.problem() is not None:
                raise invalid("rules", "set")        # правило на набор, которого нет, или не того вида
            if len(after.dst) + len(after.src) > SETS and len(after.dst) + len(after.src) > len(before.dst) + len(before.src):
                raise ApiError("limit", {"why": "sets", "max": SETS})   # образ, текст операции и ответ состояния растут с числом наборов
            held = self._desired.get(RESOURCE)
            view = self._view(elems=False)              # постановке нужны имена наборов, не их состав
            self._desired.put(RESOURCE, after.body(), (held.gen if held is not None else 0) + 1,
                              lambda _held: self._apply(after, view))
            self._image = after
            # наборы назначений, которых в ядре не было, встали пустыми — наученное в них. Новый
            # набор (команда его только что завела) наполняет вызывающий: `dst_ensure`
            lost = [n for n in before.dst if n in after.dst and (view is None or n not in view.sets)]
            warm = [*lost, *(n for n in fresh if n not in lost)]
            if warm and not self._warm(warm, deadline) and lost:
                self._returned = False                  # как в `_check_table`: снимок не затирать пустыми наборами
            return True

    # ── хост ─────────────────────────────────────────────────────────────────
    def _view(self, *, elems: bool) -> View | None:
        """Таблица из ядра; `elems` — с элементами наборов (иначе `-t`: вид `bare`)."""
        args = ["-j", "list", "table", FAMILY, TABLE] if elems else ["-t", "-j", "list", "table", FAMILY, TABLE]
        done = listed(self._host, args, timeout=READ_S)
        if done is None:
            return None                          # таблицы нет; иной отказ nft — «не прочитать», не «нет»
        try:
            return table.parse(done.out, bare=not elems)
        except ValueError:
            raise ApiError("failed", {"why": "output", "program": "nft"}) from None

    def _named(self, names: Sequence[str]) -> list[tuple[str, tuple[str, ...]]]:
        """Состав названных наборов, по порядку названного; набора нет — его нет в ответе."""
        # имя не по форме набора транзита ушло бы в argv `nft` и могло бы прочитаться ключом — такие ищутся в таблице
        if len(names) > NAMED_READS or not all(table.is_name(n) for n in names):
            view = self._view(elems=True)
            return [] if view is None else [(name, view.sets[name]) for name in names if name in view.sets]
        out: list[tuple[str, tuple[str, ...]]] = []
        for name in names:
            done = listed(self._host, ["-j", "list", "set", FAMILY, TABLE, name], timeout=READ_S)
            if done is None:
                continue                         # набора (или таблицы) нет
            try:
                out.append((name, table.parse_set(done.out)))
            except ValueError:
                raise ApiError("failed", {"why": "output", "program": "nft"}) from None
        return out

    def _apply(self, image: Image, view: View | None) -> None:
        text = table.render(image, have=view.sets if view is not None else ())
        self._host.run(["nft", "-f", "-"], timeout=APPLY_S, stdin=text.encode("ascii"))

    def _warm(self, names: Sequence[str], deadline: float | None = None) -> bool:
        """Вернуть в наборы назначений наученное из снимка; ответ — вернулось ли (вернуть
        было нечего — тоже да). Не вышло — строка в журнал: таблица на месте, наборы
        наполнит резолвер. `deadline` — срок команды (старт и такт идут без него):
        постановке остаётся его остаток."""
        try:
            found = self._load()
            text = "".join(table.render_add(name, found[name][:LEARNED_MAX]) for name in names if found.get(name))
            if text:
                timeout = APPLY_S if deadline is None else min(APPLY_S, deadline - self._clock())
                if timeout < 1.0:
                    log.warning("наученные адреса транзита не возвращены: срок команды вышел — наборы научит резолвер")
                    return False
                self._host.run(["nft", "-f", "-"], timeout=timeout, stdin=text.encode("ascii"))
                log.info("наученные адреса транзита возвращены в наборы: %d",
                         sum(len(found[name]) for name in names if found.get(name)))
        except (ApiError, OSError, ValueError) as e:
            log.warning("наученные адреса транзита не возвращены: %s", e)
            return False
        return True

    def _covered(self, image: Image, view: View) -> bool:
        """Снимок уже весь в ядре: каждый адрес каждого набора назначений снимка стоит в своём
        наборе ядра (устаревший или нечитаемый снимок — пустой, его покрывает что угодно)."""
        found = self._load()
        return all(set(addrs[:LEARNED_MAX]) <= set(view.sets.get(name, ()))
                   for name, addrs in found.items() if name in image.dst)

    def _load(self) -> dict[str, list[str]]:
        """Снимок наученных адресов; нет, устарел или не читается — пусто."""
        try:
            body: Any = self._kept if self._learned is None else \
                json.loads(self._host.read(self._learned, limit=LEARNED_BYTES))
            if body is None:
                return {}
            # снимок живого процесса тот же состав подтверждал и после `at` — до LEARNED_REFRESH_S (момент
            # продлевается раз в столько, обрыв питания застаёт его отставшим); снимок остановки подтверждён в `at`
            seen = float(body["at"]) + (0.0 if body.get("stop") is True else LEARNED_REFRESH_S)
            if self._clock() - seen > LEARNED_MAX_AGE_S:
                return {}
            return {str(name): [str(a) for a in addrs] for name, addrs in body["sets"].items()
                    if table.is_name(str(name)) and isinstance(addrs, list)}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ApiError) as e:
            # молчать нельзя: без снимка транзит после перезагрузки «холодный», и узнать об этом больше неоткуда
            log.warning("снимок наученных адресов транзита не прочитан (%s) — наборы научит резолвер", type(e).__name__)
            return {}

    def _save(self, image: Image, view: View, *, stop: bool = False) -> None:
        """Состав наборов ядра — в снимок. Снимок заменяется составом ядра, только когда в
        этой жизни процесса он вернулся в наборы целиком (старт или возврат всей таблицы) либо
        ядро его уже покрывает: иначе после неудачного возврата на старте (срок `nft`, отказ)
        первый же такт записал бы в снимок почти пустые наборы, и наученное до перезагрузки
        пропало бы насовсем. Пока снимок не вернулся — он остаётся как есть (и истекает по
        своему сроку). Вид без элементов (`bare`) снимок не пишет никогда: в нём наборы пусты не
        потому, что пусты в ядре, — наученное было бы затёрто. Состав тот же, что у снимка, записанного
        этой жизнью процесса, и снимок моложе `LEARNED_REFRESH_S` — диск не трогается; `stop` (остановка)
        пишет всегда, с отметкой `stop`: момент такого снимка — точный."""
        if view.bare:
            return
        if not self._returned:
            if not self._covered(image, view):
                self._saved_at = self._clock()      # снова сверить — в срок следующего снимка, не каждым тактом
                return
            self._returned = True
        sets = {name: list(view.sets.get(name, ()))[:LEARNED_MAX] for name in image.dst}
        total = sum(len(v) for v in sets.values())
        if total > LEARNED_TOTAL:                   # снимок обязан читаться обратно: урезаем самые большие наборы
            share = max(1, LEARNED_TOTAL // max(1, len(sets)))
            sets = {name: addrs[:share] for name, addrs in sets.items()}
            log.warning("наученных адресов транзита %d — в снимок идёт не больше %d на набор", total, share)
        mark = _composition(sets)
        now = self._clock()
        if not stop and self._written is not None and self._written[0] == mark \
                and now - self._written[1] < LEARNED_REFRESH_S:
            self._saved_at = now
            return
        snap: dict[str, Any] = {"at": now, "sets": sets}
        if stop:
            snap["stop"] = True
        try:
            if self._learned is None:
                self._kept = snap
            else:
                self._host.write(self._learned, json.dumps(snap, separators=(",", ":")).encode("ascii"), mode=0o600)
            self._saved_at = self._clock()
            self._written = (mark, now)
        except (OSError, ApiError) as e:
            log.warning("наученные адреса транзита не сохранены: %s", e)


def _composition(sets: dict[str, list[str]]) -> str:
    """Отпечаток состава снимка: порядок адресов в выводе `nft` составом не считается. Отпечаток, а не копия:
    наборы назначений — до сотен тысяч адресов."""
    canon = json.dumps({name: sorted(addrs) for name, addrs in sets.items()}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("ascii")).hexdigest()


def _named(name: str) -> None:
    if not table.is_name(name):
        raise invalid("name", "shape")

