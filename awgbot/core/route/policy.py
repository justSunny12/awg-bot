"""policy.py — политика маршрутизации транзита: правила выбора таблиц (`ip rule`)
и маршруты по умолчанию таблиц фичи и слотов.

Образ — в принятом состоянии (`route.policy`; форма и «чьи правила» — `rules.py`).
Каждая правка образа приводит к нему ядро: недостающие правила ставятся, свои
лишние снимаются, маршруты таблиц заменяются, таблицы убранных слотов очищаются.
Правило и маршрут — постоянная обвязка, не рубильник: сами по себе они трафик не
уводят (метить некому, пока переход маркировки снят), поэтому стоят всегда, и зонд
живости может проверить путь и в деградации. Линка нет — маршрут в него не
ставится: это не отказ команды, а часть образа в `missed` (`no_link`); образ
принят, такт ставит маршрут, когда линк поднят. Правила и маршруты таблиц
перезагрузку не переживают — старт службы хоста ставит их заново из образа.

Чужие правила, даже ведущие в те же таблицы, не трогаются. Таблицы убранных слотов
очищаются только правкой образа, не тактом: о чужих таблицах такт не судит. Маршрут
таблицы фичи образ может и не вести (`active_put(table, None)` — шлюзов не осталось):
тогда такт о таблице фичи ядро не спрашивает вовсе, а стоявший маршрут снимает правка.

Такт в покое спрашивает маршруты всех таблиц образа одной программой (`_standing`). Этот ответ
только подтверждает «маршрут стоит»; таблица, о которой он этого не сказал, читается сама — прямо
перед постановкой. Пачка `ip -batch` не годится: отказ чтения таблицы в ней — пустой список и код 0,
как у удачи, а команды из файла хост не сверяет с перечнем программ (`os/ipexec.py`).

Команды `ip` короткие, но их много (таблица на слот): у постановки и у чтения
общий бюджет времени — класс операции, и каждая команда получает не больше
остатка. Бюджет вышел — остальное в `missed` (постановка) или отказ
`failed{why: timeout, program: ip}` (чтение) — тот же, что у одной `ip`, снятой по
сроку: беда для вызывающего одна, и исход известен — следующая программа не
запускалась; на живом хосте это миллисекунды.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import replace
from typing import Any, Callable, Final, Iterable

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.os import gate
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.core.route.model import (KERNEL_TABLES, MISS_TEXT, SLOT_MAX, SLOT_MIN, PolicyMiss, PolicyMissWhy,
                                     PolicyPart, PolicyResult, PolicyState, SlotState)
from awgbot.core.route.rules import Image, del_argv, dev_of, is_shape, mark_rule, marked, matches, part_of, rule_argv
from awgbot.proto.errors import ApiError, clip, invalid
from awgbot.proto.types import Addr4, IfName

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "route.policy"
APPLY_S: Final = timeouts.LOCAL_APPLY / 3      # бюджет постановки: меньше класса, отказ успевает уйти ответом
READ_S: Final = timeouts.LOCAL_READ - 1.0      # бюджет чтения
IP_S: Final = 3.0                              # одной команде `ip` — не больше этого
OUT_MAX: Final = 1 << 20                       # байт вывода `ip -j`, больше — не разбираем
MISSED_MAX: Final = SLOT_MAX * 2 + 3           # частей образа в ответе


# ── бюджет времени ───────────────────────────────────────────────────────────

class _Budget:
    def __init__(self, seconds: float, clock: Callable[[], float]) -> None:
        self._until = clock() + seconds
        self._clock = clock

    def left(self) -> float:
        return self._until - self._clock()

    def timeout(self) -> float:
        """Потолок следующей команде; бюджет вышел — 0 (команда не запускается)."""
        return max(0.0, min(IP_S, self.left()))


class _Out:
    """Что не встало: части образа для ответа, не больше предела числом."""
    def __init__(self) -> None:
        self.missed: list[PolicyMiss] = []

    def add(self, part: PolicyPart, slot: int | None, why: PolicyMissWhy = "failed", text: str = "") -> None:
        if len(self.missed) < MISSED_MAX:
            self.missed.append(PolicyMiss(part, slot, why, clip(text, MISS_TEXT)))


def _said(missed: Iterable[PolicyMiss]) -> str:
    """Что не встало — строкой журнала."""
    return "; ".join(f"{m.part}{'' if m.slot is None else m.slot}: {m.why} {m.text}".strip() for m in missed)


# ── политика ─────────────────────────────────────────────────────────────────

class PolicyOps:
    def __init__(self, host: Host, desired: Desired, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._host: Final = host
        self._desired: Final = desired
        self._clock: Final = clock
        self._lock: Final = Gate("policy")       # ожидание 20 с + постановка `APPLY_S` 20 с — в классе «применение»
        self._image: Image | None = None
        self._told = ""                          # о чём такт уже написал в журнал: лежащий линк — не каждую минуту

    # ── команды ──────────────────────────────────────────────────────────────
    # Номер таблицы сверяется первой строкой, до замка: правка с негодной таблицей во время такта
    # иначе ждала бы замок и могла получить `busy` вместо `invalid` — и агент повторил бы её.
    def rule_put(self, table: int, mark: int) -> PolicyResult:
        _span_clear(table)
        self._moved(table)
        return self._edit(lambda before: replace(self._based(before, table), mark=mark))

    def active_put(self, table: int, link: IfName | None) -> PolicyResult:
        _span_clear(table)
        self._moved(table)
        if link is None:
            return self._unroute(table)
        return self._edit(lambda before: replace(self._based(before, table), active=str(link)))

    def _unroute(self, table: int) -> PolicyResult:
        """«Маршрута нет»: образ без маршрута таблицы фичи, стоявший в ядре — снят. Без этого образ вёл бы
        маршрут в линк ушедшего шлюза, и такт каждым кругом ставил бы его заново и выяснял, есть ли линк.
        Образа нет или маршрута в нём уже нет — образ не меняется и не заводится (хосту без политики она не
        нужна), а ядро всё равно проверяется: снятие, не дошедшее до ядра прошлым вызовом, доводит повтор."""
        with self._lock:
            before = self._accepted()
            if before.table == 0 or before.active is None:
                budget, out = _Budget(APPLY_S, self._clock), _Out()
                self._route_del(table, budget, out)
                return PolicyResult(False, tuple(out.missed))
        return self._edit(lambda img: replace(self._based(img, table), active=None))

    def slot_put(self, table: int, slot: int, link: IfName, via: str | None) -> PolicyResult:
        """`via` не назван (None) при том же линке — остаётся заданный раньше:
        политику слота утверждают два пути (сверка транзита — без шлюза
        маршрута, адреса в туннеле — с ним для запасного слота в зоне), и без
        этого образ качался бы между ними каждую сверку. Другой линк — `via`
        тот, что назван."""
        _span_clear(table)
        self._moved(table)

        def change(before: Image) -> Image:
            image = self._based(before, table)
            held = next((s for s in image.slots if s[0] == slot), None)
            gateway = held[2] if via is None and held is not None and held[1] == str(link) else via
            rest = tuple(s for s in image.slots if s[0] != slot)
            return replace(image, slots=tuple(sorted((*rest, (slot, str(link), gateway)))))
        return self._edit(change)

    def slot_drop(self, table: int, slot: int) -> PolicyResult:
        _span_clear(table)                       # снятие слота очищает таблицу `table + slot` — до замка и до ядра
        self._moved(table)
        with self._lock:
            before = self._accepted()
            if before.table == 0 or all(s[0] != slot for s in before.slots):
                # слота в образе нет (или образа нет), а в ядре он мог остаться от прежней жизни:
                # снять его правило и очистить таблицу; образ не меняется
                budget, out = _Budget(APPLY_S, self._clock), _Out()
                want = mark_rule(1 << slot, table + slot)
                try:
                    stale = [r for r in self._rules(budget) if matches(want, r)]
                except ApiError as e:
                    out.add("slot_rule", slot, text=_detail(e))
                    return PolicyResult(False, tuple(out.missed))
                self._drop_rules(stale, table, budget, out)
                self._flush(table + slot, slot, budget, out)
                return PolicyResult(False, tuple(out.missed))
        return self._edit(lambda img: replace(img, slots=tuple(s for s in img.slots if s[0] != slot)))

    def policy_state(self) -> PolicyState:
        with self._lock.within(gate.READ):
            image = self._accepted()
            if image.table == 0:
                return PolicyState(False, None, ())
            budget = _Budget(READ_S, self._clock)
            have = self._rules(budget)
            rule = image.mark is not None and any(matches(mark_rule(image.mark, image.table), r) for r in have)
            route = self._route(image.table, budget)
            slots = tuple(SlotState(s, any(matches(mark_rule(1 << s, image.table + s), r) for r in have),
                                    dev_of(self._route(image.table + s, budget)))
                          for s, _link, _via in image.slots)
            return PolicyState(rule, dev_of(route), slots)

    # ── старт, такт ──────────────────────────────────────────────────────────
    def restore(self) -> None:
        """Старт службы хоста: правила и маршруты образа — в ядро (перезагрузку они не пережили)."""
        with self._lock:
            image = self._accepted()
            if image.table == 0:
                return
            missed = self._apply(image, None)
            if missed:
                log.warning("политика маршрутизации при старте встала не целиком: %s", _said(missed))

    def check(self) -> None:
        """Такт: недостающее — поставить, своё лишнее — снять; что не встало —
        строкой в журнал, один раз на одинаковый список (линк слота может
        лежать днями). Замок занят командой — такт пропускает круг."""
        with self._lock.idle() as free:
            if not free:
                return
            image = self._accepted()
            if image.table == 0:
                return
            said = _said(self._apply(image, None, tick=True))
            if said and said != self._told:
                log.info("политика маршрутизации: не встало — %s", said)
            self._told = said

    # ── образ ────────────────────────────────────────────────────────────────
    def _accepted(self) -> Image:
        if self._image is None:
            held = self._desired.get(RESOURCE)
            try:
                self._image = Image() if held is None else Image.of(held.body)
            except ValueError:
                log.error("принятый образ политики маршрутизации не читается — считаю, что его нет")
                self._image = Image()
        return self._image

    def _based(self, before: Image, table: int) -> Image:
        """Образ, в котором правится часть: есть — он (его таблица — уже `table`, `_moved`),
        нет — образ, принятый из ядра (`_adopt`)."""
        return self._adopt(table) if before.table == 0 else before

    def _moved(self, table: int) -> None:
        """Номер таблицы в настройках сменили: образ целиком переезжает на новый. Прежние правила и маршруты
        снимаются первыми: номера таблиц слотов (`table + slot`) прежней и новой могут перекрыться, и уборка
        после постановки сняла бы новое. Не снятое называет журнал, такт о прежних таблицах уже не судит."""
        with self._lock:
            before = self._accepted()
            if before.table in (0, table):
                return
            log.warning("политика маршрутизации: таблица %d сменена на %d — переношу", before.table, table)
            budget, out = _Budget(APPLY_S / 2, self._clock), _Out()
            try:
                have = self._rules(budget)
            except ApiError as e:
                if e.name == "unavailable":
                    raise
                out.add("rule", None, text=_detail(e))
                have = []
            self._drop_rules([r for r in have if any(matches(w, r) for w in before.rules())], before.table, budget, out)
            if before.active is not None:
                self._route_del(before.table, budget, out)
            for slot, _link, _via in before.slots:
                self._flush(before.table + slot, slot, budget, out)
            if out.missed:
                log.warning("политика маршрутизации: прежняя таблица %d снята не целиком: %s", before.table, _said(out.missed))
        self._edit(lambda image: replace(image, table=table))

    def _adopt(self, table: int) -> Image:
        """Первый образ — из того, что уже стоит в ядре нашей формы: правило фичи
        (его метка), маршрут таблицы фичи, слоты с правилом и маршрутом (линк и
        шлюз маршрута — из ядра). Иначе первая правка после потери образа
        сочла бы стоящее лишним и сняла его, чтобы следующим шагом поставить
        заново, — окно без пути зонда и адресов в туннеле. Ядро не читается —
        образ пустой: правка поставит своё, остальное вернёт такт."""
        image = Image(table)
        budget = _Budget(READ_S, self._clock)
        try:
            have = self._rules(budget)
        except ApiError as e:
            if e.name == "unavailable":
                raise
            return image
        marks = {m for r in have if (m := marked(r)) is not None and str(r.get("table")) == str(table)}
        slots: list[tuple[int, str, str | None]] = []
        for s in range(SLOT_MIN, SLOT_MAX + 1):
            if any(matches(mark_rule(1 << s, table + s), r) for r in have):
                route = self._route_quiet(table + s, budget)
                link = dev_of(route)
                if link is not None:
                    gateway = (route or {}).get("gateway")
                    slots.append((s, str(link),
                                  str(gateway) if isinstance(gateway, str) and is_shape(Addr4, gateway) else None))
        active = dev_of(self._route_quiet(table, budget))
        mark = next(iter(sorted(marks))) if len(marks) == 1 else None
        return Image(table, mark, str(active) if active is not None else None, tuple(slots))

    def _route_quiet(self, table: int, budget: _Budget) -> dict[str, Any] | None:
        try:
            return self._route(table, budget)
        except ApiError:
            return None

    def _edit(self, change: Callable[[Image], Image]) -> PolicyResult:
        with self._lock:
            before = self._accepted()
            after = change(before)
            if after == before:                     # образ тот же, а прошлая постановка могла не дойти: сверить с ядром
                return PolicyResult(False, tuple(self._apply(after, None)))
            held = self._desired.get(RESOURCE)
            missed: list[PolicyMiss] = []
            self._desired.put(RESOURCE, after.body(), (held.gen if held is not None else 0) + 1,
                              lambda _held: missed.extend(self._apply(after, before)))
            self._image = after
            return PolicyResult(True, tuple(missed))

    # ── хост ─────────────────────────────────────────────────────────────────
    def _apply(self, image: Image, before: Image | None, *, tick: bool = False) -> list[PolicyMiss]:
        """Привести ядро к образу. `before` — прежний образ (таблицы убранных
        слотов очищаются); None — такт или старт, чужие таблицы не трогаются.
        `tick` — такт: стоящие маршруты подтверждаются одним чтением (`_standing`).
        Что не встало — частями образа; исключений наружу нет, кроме «нет `ip`»."""
        budget, out = _Budget(APPLY_S, self._clock), _Out()
        try:
            have = self._rules(budget)
        except ApiError as e:
            if e.name == "unavailable":
                raise                               # `ip` нет вовсе — это не «не встало», а отказ команды
            out.add("rule", None, text=_detail(e))
            return out.missed
        want = image.rules()
        stale = [r for r in have if image.mine(r) and not any(matches(w, r) for w in want)]
        self._drop_rules(stale, image.table, budget, out)
        for rule in want:
            if any(matches(rule, r) for r in have):
                continue
            owner, slot = part_of(rule, image.table)
            if self._ip(["rule", "add", *rule_argv(rule)], budget, out, owner, slot):
                log.info("политика маршрутизации: правило поставлено — %s", " ".join(rule_argv(rule)))
        standing = self._standing(image, budget) if tick else frozenset()
        for table, link, via in image.routes():
            if table in standing:
                continue
            slot = None if table == image.table else table - image.table
            part: PolicyPart = "route" if slot is None else "slot_route"
            try:
                cur = self._route(table, budget)
            except ApiError as e:
                out.add(part, slot, text=_detail(e))
                continue
            if _leads(cur, link, via):
                continue
            argv = ["route", "replace", "default", *(["via", via] if via else []), "dev", link, "table", str(table)]
            if self._ip(argv, budget, out, part, slot, link=link):
                log.info("политика маршрутизации: маршрут таблицы %d — в %s", table, link)
        if before is not None:
            gone = {s for s, _l, _v in before.slots} - {s for s, _l, _v in image.slots}
            for s in sorted(gone):
                self._flush(image.table + s, s, budget, out)
            if before.active is not None and image.active is None:
                self._route_del(image.table, budget, out)
        return out.missed

    def _standing(self, image: Image, budget: _Budget) -> frozenset[int]:
        """Таблицы образа, чей маршрут по умолчанию стоит как надо, — одним чтением всех таблиц ядра. Отказ, ответ не
        по форме, таблица под именем из `rt_tables` или без маршрута — таблицы в ответе просто нет: её прочитает
        `_route`. Таблица одна — чтение ничего не сберегло бы."""
        want = image.routes()
        if len(want) < 2:
            return frozenset()
        try:
            rows = self._json(["-4", "route", "show", "table", "all", "default"], budget)
        except ApiError:
            return frozenset()
        first: dict[str, dict[str, Any]] = {}            # первый маршрут таблицы — его же берёт `_route`
        for r in rows:
            if isinstance(r, dict) and r.get("dst") == "default":
                first.setdefault(str(r.get("table")), r)
        return frozenset(table for table, link, via in want if _leads(first.get(str(table)), link, via))

    def _route_del(self, table: int, budget: _Budget, out: _Out) -> None:
        """Маршрут по умолчанию таблицы фичи — прочь, только если стоит: снятие отсутствующего — отказ `ip`, и
        вызывающий повторял бы его без конца (линк ушедшего шлюза снят — ядро уже убрало его маршруты). Снимается
        ровно маршрут по умолчанию, не вся таблица."""
        try:
            cur = self._route(table, budget)
        except ApiError as e:
            out.add("route", None, text=_detail(e))
            return
        if cur is not None and self._ip(["route", "del", "default", "table", str(table)], budget, out, "route", None):
            log.info("политика маршрутизации: маршрут таблицы %d снят", table)

    def _drop_rules(self, rules: Iterable[dict[str, Any]], table: int, budget: _Budget, out: _Out) -> None:
        for r in rules:
            argv = del_argv(r)
            part, slot = part_of(r, table)
            if self._ip(["rule", "del", *argv], budget, out, part, slot):
                log.info("политика маршрутизации: правило снято — %s", " ".join(argv))

    def _flush(self, table: int, slot: int, budget: _Budget, out: _Out) -> None:
        if self._ip(["route", "flush", "table", str(table)], budget, out, "slot_route", slot):
            log.info("политика маршрутизации: таблица %d очищена", table)

    def _ip(self, argv: list[str], budget: _Budget, out: _Out, part: PolicyPart, slot: int | None, *,
            link: str | None = None) -> bool:
        """`ip …` в пределах бюджета; отказ — частью образа в `missed`, True — выполнено.
        Маршрут в линк (`link`) не встал, а самого линка нет, — `no_link`: это не сбой, такт
        поставит маршрут, когда линк поднимут."""
        timeout = budget.timeout()
        if timeout <= 0:
            out.add(part, slot)                     # время постановки вышло: программа не запускалась
            return False
        try:
            self._host.run(["ip", *argv], timeout=timeout)
            return True
        except ApiError as e:
            out.add(part, slot, "no_link" if link is not None and not self._link_up(link, budget) else "failed",
                    _detail(e))
            return False

    def _link_up(self, link: str, budget: _Budget) -> bool:
        """Есть ли интерфейс в ядре; не узнать (бюджет вышел, отказ) — есть: тогда это сбой, а не «линка нет»."""
        timeout = budget.timeout()
        if timeout <= 0:
            return True
        try:
            return self._host.run(["ip", "link", "show", "dev", link], timeout=timeout, ok=(0, 1)).code == 0
        except ApiError:
            return True

    def _rules(self, budget: _Budget) -> list[dict[str, Any]]:
        return [r for r in self._json(["rule", "show"], budget) if isinstance(r, dict)]

    def _route(self, table: int, budget: _Budget) -> dict[str, Any] | None:
        """Маршрут по умолчанию таблицы со слов ядра; нет — None (таблицы, в
        которую ещё ничего не клали, для ядра не существует — это тоже «нет»)."""
        for r in self._json(["route", "show", "table", str(table)], budget, ok=(0, 2)):
            if isinstance(r, dict) and r.get("dst") == "default":
                return r
        return None

    def _json(self, argv: list[str], budget: _Budget, *, ok: tuple[int, ...] = (0,)) -> list[Any]:
        timeout = budget.timeout()
        if timeout <= 0:
            # программа не запускалась: не «исход не узнан» (`timeout`), а отказ чтения, как у `ip`, снятой по сроку
            raise ApiError("failed", {"why": "timeout", "program": "ip"})
        done = self._host.run(["ip", "-j", *argv], timeout=timeout, ok=ok)
        if done.code != 0:
            return []
        if len(done.out) > OUT_MAX:
            raise ApiError("failed", {"why": "output", "program": "ip"})
        try:
            got = json.loads(done.out or "[]")
        except ValueError:
            raise ApiError("failed", {"why": "output", "program": "ip"}) from None
        return got if isinstance(got, list) else []


def _leads(route: dict[str, Any] | None, link: str, via: str | None) -> bool:
    """Маршрут ядра ведёт туда, куда велит образ: в тот линк и через тот шлюз."""
    return dev_of(route) == link and (route or {}).get("gateway") == via


def _span_clear(table: int) -> None:
    """Таблица фичи и таблицы её слотов (`table + slot`) не задевают служебных таблиц ядра:
    иначе маршрут слота заменил бы маршрут по умолчанию основной таблицы, а снятие слота
    очистило бы её. Отказ — до образа и до команд ядра."""
    if any(table <= t <= table + SLOT_MAX for t in KERNEL_TABLES):
        raise invalid("table", "range")


def _detail(e: ApiError) -> str:
    """Что ответила программа (или хост за неё): текст системы отказа, иначе его причина кодом."""
    data = e.data or {}
    return str(data.get("detail") or data.get("why") or e.name).strip()
