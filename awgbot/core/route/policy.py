"""policy.py — политика маршрутизации транзита: правила выбора таблиц (`ip rule`)
и маршруты по умолчанию таблиц фичи и слотов.

Образ — в принятом состоянии (`route.policy`): таблица и метка фичи, несущий
линк, слоты, адрес второй стороны линка пары. Каждая правка образа приводит к
нему ядро: недостающие правила ставятся, свои лишние снимаются, маршруты
таблиц заменяются, таблицы убранных слотов очищаются. Правило и маршрут —
постоянная обвязка, не рубильник: сами по себе они трафик не уводят (метить
некому, пока переход маркировки снят), поэтому стоят всегда, и зонд живости
может проверить путь и в деградации. Линка нет — маршрут в него не ставится:
это не отказ команды, а строка в `failed`; образ принят, такт ставит
маршрут, когда линк поднят. Правила и маршруты таблиц перезагрузку не
переживают — старт core ставит их заново из образа.

Своими считаются правила по метке с маской вида `0xM/0xM`, где метка и
таблица отвечают друг другу (метка фичи → таблица фичи, бит слота → таблица
слота), и правило линка пары (`iif awgpair` в таблицу фичи). Чужие правила,
даже ведущие в те же таблицы (правило зоны резерва `iif awggr-h`, приоритет
150), не трогаются. Таблицы убранных слотов очищаются только правкой образа,
не тактом: о чужих таблицах такт не судит.

Команды `ip` короткие, но их много (таблица на слот): у постановки и у чтения
общий бюджет времени — класс операции, и каждая команда получает не больше
остатка. Бюджет вышел — остальное в `failed` (постановка) или отказ `timeout`
(чтение); на живом хосте это миллисекунды.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Final, Iterable

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.os import gate
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.core.route.model import FAILED_LINE, SLOT_MAX, SLOT_MIN, TABLE_MAX, TABLE_MIN, PolicyResult, PolicyState, SlotState
from awgbot.proto.errors import ApiError, clip, invalid
from awgbot.proto.types import SHAPES, Addr4, IfName

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "route.policy"
PAIR_LINK: Final = "awgpair"                   # линк пары серверов: правило с него — в таблицу фичи
RFPEER_PREF: Final = 151                       # приоритет правила линка пары (150 — правило зоны резерва)
APPLY_S: Final = timeouts.LOCAL_APPLY / 3      # бюджет постановки: меньше класса, отказ успевает уйти ответом
READ_S: Final = timeouts.LOCAL_READ - 1.0      # бюджет чтения
IP_S: Final = 3.0                              # одной команде `ip` — не больше этого
OUT_MAX: Final = 1 << 20                       # байт вывода `ip -j`, больше — не разбираем


# ── образ ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Image:
    """Принятый образ политики. `table == 0` — образа нет. `mark is None` —
    правило фичи не ведётся (`rule_put` ещё не было)."""
    table: int = 0
    mark: int | None = None
    active: str | None = None
    slots: tuple[tuple[int, str, str | None], ...] = ()     # (слот, линк, шлюз маршрута или None)
    rfpeer: str | None = None

    def body(self) -> dict[str, Any]:
        return {"table": self.table, "mark": self.mark, "active": self.active,
                "slots": [[s, link, via] for s, link, via in self.slots], "rfpeer": self.rfpeer}

    @classmethod
    def of(cls, body: Any) -> "Image":
        """Образ из записи на диске; запись не по форме — `ValueError`."""
        if not isinstance(body, dict):
            raise ValueError("образ политики")
        table, mark, active, slots, rfpeer = (body.get(k) for k in ("table", "mark", "active", "slots", "rfpeer"))
        if type(table) is not int or not TABLE_MIN <= table <= TABLE_MAX - SLOT_MAX:
            raise ValueError("таблица")
        if mark is not None and (type(mark) is not int or not 1 <= mark <= 0x7FFFFFFF):
            raise ValueError("метка")
        if active is not None and not _is(IfName, active):
            raise ValueError("линк")
        if rfpeer is not None and not _is(Addr4, rfpeer):
            raise ValueError("адрес линка пары")
        out: list[tuple[int, str, str | None]] = []
        for item in slots if isinstance(slots, list) else ():
            if not (isinstance(item, list) and len(item) == 3):
                raise ValueError("слот")
            s, link, via = item
            if type(s) is not int or not SLOT_MIN <= s <= SLOT_MAX or not _is(IfName, link) \
                    or (via is not None and not _is(Addr4, via)):
                raise ValueError("слот")
            out.append((s, link, via))
        return cls(table, mark, active, tuple(out), rfpeer)

    # что должно стоять в ядре
    def rules(self) -> list[dict[str, str]]:
        """Правила образа в виде, сравнимом с выводом `ip -j rule`."""
        out: list[dict[str, str]] = []
        if self.mark is not None:
            out.append(_mark_rule(self.mark, self.table))
        for s, _link, _via in self.slots:
            out.append(_mark_rule(1 << s, self.table + s))
        if self.rfpeer is not None:
            out.append(_pair_rule(self.rfpeer, self.table))
        return out

    def routes(self) -> list[tuple[int, str, str | None]]:
        """(таблица, линк, шлюз) маршрутов по умолчанию, которые ведёт образ."""
        out: list[tuple[int, str, str | None]] = []
        if self.active is not None:
            out.append((self.table, self.active, None))
        out.extend((self.table + s, link, via) for s, link, via in self.slots)
        return out

    def mine(self, rule: dict[str, Any]) -> bool:
        """Правило ядра — наше (по форме), независимо от того, желанно ли оно."""
        table = str(rule.get("table", ""))
        if rule.get("iif") == PAIR_LINK:
            return table == str(self.table)
        mark = _marked(rule)
        if mark is None:
            return False
        if self.mark is not None and mark == self.mark and table == str(self.table):
            return True
        for s in range(SLOT_MIN, SLOT_MAX + 1):
            if mark == 1 << s and table == str(self.table + s):
                return True
        return False


def _hex(mark: int) -> str:
    """Метка с маской, как её принимает `ip rule`: маска равна метке."""
    return f"0x{mark:x}/0x{mark:x}"


def _marked(rule: dict[str, Any]) -> int | None:
    """Метка правила ядра, если его маска равна метке (наша форма); иначе None.
    `ip -j rule` печатает метку и маску отдельными полями (`fwmark`, `fwmask`),
    прежние выпуски — одной строкой «0x1/0x1»; маски нет — она полная."""
    raw = rule.get("fwmark")
    if not isinstance(raw, str):
        return None
    mark, _, mask = raw.partition("/")
    mask = str(rule.get("fwmask", mask or ""))
    try:
        value = int(mark, 16)
        return value if mask and int(mask, 16) == value else None
    except ValueError:
        return None


def _mark_rule(mark: int, table: int) -> dict[str, str]:
    return {"fwmark": _hex(mark), "table": str(table)}


def _pair_rule(peer4: str, table: int) -> dict[str, str]:
    return {"src": peer4, "iif": PAIR_LINK, "table": str(table), "priority": str(RFPEER_PREF)}


def _matches(want: dict[str, str], have: dict[str, Any]) -> bool:
    """Правило ядра отвечает желаемому: совпадают метка с маской и таблица
    (правило по метке) или источник, входной линк и таблица (правило линка
    пары); приоритет правила по метке назначает ядро, и он не сравнивается."""
    if "iif" in want:
        return all(str(have.get(k, "")) == want[k] for k in ("src", "iif", "table"))
    return _marked(have) == int(want["fwmark"].partition("/")[0], 16) and str(have.get("table", "")) == want["table"]


def _rule_argv(rule: dict[str, str]) -> list[str]:
    """Аргументы `ip rule add` для желаемого правила."""
    if "iif" in rule:
        return ["from", rule["src"], "iif", rule["iif"], "lookup", rule["table"], "pref", rule["priority"]]
    return ["fwmark", rule["fwmark"], "lookup", rule["table"]]


def _del_argv(have: dict[str, Any]) -> list[str]:
    """Аргументы `ip rule del` для правила ядра — ровно для него: с его приоритетом."""
    out = ["pref", str(have.get("priority", ""))]
    mark = _marked(have)
    if mark is not None:
        out += ["fwmark", _hex(mark)]
    if have.get("src") not in (None, "all"):
        out += ["from", str(have["src"])]
    if have.get("iif"):
        out += ["iif", str(have["iif"])]
    return out + ["lookup", str(have.get("table", ""))]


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
    """Что не встало: строки для ответа, не длиннее предела и не больше предела числом."""
    def __init__(self) -> None:
        self.lines: list[str] = []

    def add(self, text: str) -> None:
        if len(self.lines) < SLOT_MAX + 3:
            self.lines.append(clip(text, FAILED_LINE))


# ── политика ─────────────────────────────────────────────────────────────────

class PolicyOps:
    def __init__(self, host: Host, desired: Desired, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._host: Final = host
        self._desired: Final = desired
        self._clock: Final = clock
        self._lock: Final = Gate("policy")       # ожидание 20 с + постановка `APPLY_S` 20 с — в классе «применение»
        self._image: Image | None = None
        self._told: tuple[str, ...] = ()           # о чём такт уже написал в журнал: лежащий линк — не каждую минуту

    # ── команды ──────────────────────────────────────────────────────────────
    def rule_put(self, table: int, mark: int) -> PolicyResult:
        return self._edit(lambda before: replace(self._based(before, table), mark=mark))

    def active_put(self, table: int, link: IfName) -> PolicyResult:
        return self._edit(lambda before: replace(self._based(before, table), active=str(link)))

    def slot_put(self, table: int, slot: int, link: IfName, via: str | None) -> PolicyResult:
        """`via` не назван (None) при том же линке — остаётся заданный раньше:
        политику слота утверждают два пути (сверка транзита — без шлюза
        маршрута, адреса в туннеле — с ним для запасного слота в зоне), и без
        этого образ качался бы между ними каждую сверку. Другой линк — `via`
        тот, что назван."""
        def change(before: Image) -> Image:
            image = self._based(before, table)
            held = next((s for s in image.slots if s[0] == slot), None)
            gateway = held[2] if via is None and held is not None and held[1] == str(link) else via
            rest = tuple(s for s in image.slots if s[0] != slot)
            return replace(image, slots=tuple(sorted((*rest, (slot, str(link), gateway)))))
        return self._edit(change)

    def slot_drop(self, table: int, slot: int) -> PolicyResult:
        with self._lock:
            before = self._accepted()
            if before.table != 0 and before.table != table:
                raise invalid("table", "mismatch")
            if before.table == 0 or all(s[0] != slot for s in before.slots):
                # слота в образе нет (или образа нет), а в ядре он мог остаться от прежней жизни:
                # снять его правило и очистить таблицу; образ не меняется
                budget, failed = _Budget(APPLY_S, self._clock), _Out()
                want = _mark_rule(1 << slot, table + slot)
                try:
                    stale = [r for r in self._rules(budget) if _matches(want, r)]
                except ApiError as e:
                    return PolicyResult(False, (clip(f"правила: {_why(e)}", FAILED_LINE),))
                self._drop_rules(stale, budget, failed)
                self._flush(table + slot, budget, failed)
                return PolicyResult(False, tuple(failed.lines))
        return self._edit(lambda img: replace(img, slots=tuple(s for s in img.slots if s[0] != slot)))

    def rfpeer_put(self, table: int, peer4: str | None) -> PolicyResult:
        return self._edit(lambda before: replace(self._based(before, table), rfpeer=peer4))

    def policy_state(self) -> PolicyState:
        with self._lock.within(gate.READ):
            image = self._accepted()
            if image.table == 0:
                return PolicyState(False, None, (), None)
            budget = _Budget(READ_S, self._clock)
            have = self._rules(budget)
            rule = image.mark is not None and any(_matches(_mark_rule(image.mark, image.table), r) for r in have)
            rfpeer = image.rfpeer if image.rfpeer is not None \
                and any(_matches(_pair_rule(image.rfpeer, image.table), r) for r in have) else None
            route = self._route(image.table, budget)
            slots = tuple(SlotState(s, any(_matches(_mark_rule(1 << s, image.table + s), r) for r in have),
                                    _dev(self._route(image.table + s, budget)))
                          for s, _link, _via in image.slots)
            return PolicyState(rule, _dev(route), slots, Addr4(rfpeer) if rfpeer is not None else None)

    # ── старт, такт ──────────────────────────────────────────────────────────
    def restore(self) -> None:
        """Старт core: правила и маршруты образа — в ядро (перезагрузку они не пережили)."""
        with self._lock:
            image = self._accepted()
            if image.table == 0:
                return
            try:
                failed = self._apply(image, None)
            except ApiError as e:
                failed = [f"правила: {_why(e)}"]
            if failed:
                log.warning("политика маршрутизации при старте встала не целиком: %s", "; ".join(failed))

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
            try:
                failed = tuple(self._apply(image, None))
            except ApiError as e:
                failed = (f"правила: {_why(e)}",)
            if failed and failed != self._told:
                log.info("политика маршрутизации: не встало — %s", "; ".join(failed))
            self._told = failed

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
        """Образ, в котором правится часть: есть — он (таблица обязана совпасть),
        нет — образ, принятый из ядра (`_adopt`)."""
        if before.table == 0:
            return self._adopt(table)
        if before.table != table:
            raise invalid("table", "mismatch")
        return before

    def _adopt(self, table: int) -> Image:
        """Первый образ — из того, что уже стоит в ядре нашей формы: правило фичи
        (его метка), маршрут таблицы фичи, слоты с правилом и маршрутом (линк и
        шлюз маршрута — из ядра), правило линка пары. Иначе первая правка после
        перехода на core (и после перезапуска гостя, у которого образ в памяти)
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
        marks = {m for r in have if (m := _marked(r)) is not None and str(r.get("table")) == str(table)}
        slots: list[tuple[int, str, str | None]] = []
        for s in range(SLOT_MIN, SLOT_MAX + 1):
            if any(_matches(_mark_rule(1 << s, table + s), r) for r in have):
                route = self._route_quiet(table + s, budget)
                link = _dev(route)
                if link is not None:
                    gateway = (route or {}).get("gateway")
                    slots.append((s, str(link), str(gateway) if isinstance(gateway, str) and _is(Addr4, gateway) else None))
        pair = next((str(r["src"]) for r in have if r.get("iif") == PAIR_LINK and str(r.get("table")) == str(table)
                     and _is(Addr4, r.get("src"))), None)
        active = _dev(self._route_quiet(table, budget))
        mark = next(iter(sorted(marks))) if len(marks) == 1 else None
        return Image(table, mark, str(active) if active is not None else None, tuple(slots), pair)

    def _route_quiet(self, table: int, budget: _Budget) -> dict[str, Any] | None:
        try:
            return self._route(table, budget)
        except ApiError:
            return None

    def _edit(self, change: Callable[[Image], Image]) -> PolicyResult:
        with self._lock:
            before = self._accepted()
            after = change(before)
            if after == before:
                return PolicyResult(False, ())
            held = self._desired.get(RESOURCE)
            failed: list[str] = []
            self._desired.put(RESOURCE, after.body(), (held.gen if held is not None else 0) + 1,
                              lambda _held: failed.extend(self._apply(after, before)))
            self._image = after
            return PolicyResult(True, tuple(failed))

    # ── хост ─────────────────────────────────────────────────────────────────
    def _apply(self, image: Image, before: Image | None) -> list[str]:
        """Привести ядро к образу. `before` — прежний образ (таблицы убранных
        слотов очищаются); None — такт или старт, чужие таблицы не трогаются.
        Что не встало — строками; исключений наружу нет."""
        budget, failed = _Budget(APPLY_S, self._clock), _Out()
        try:
            have = self._rules(budget)
        except ApiError as e:
            if e.name == "unavailable":
                raise                               # `ip` нет вовсе — это не «не встало», а отказ команды
            failed.add(f"правила: {_why(e)}")
            return failed.lines
        want = image.rules()
        stale = [r for r in have if image.mine(r) and not any(_matches(w, r) for w in want)]
        self._drop_rules(stale, budget, failed)
        for rule in want:
            if any(_matches(rule, r) for r in have):
                continue
            if self._ip(["rule", "add", *_rule_argv(rule)], budget, failed, f"правило {' '.join(_rule_argv(rule))}"):
                log.info("политика маршрутизации: правило поставлено — %s", " ".join(_rule_argv(rule)))
        for table, link, via in image.routes():
            try:
                cur = self._route(table, budget)
            except ApiError as e:
                failed.add(f"таблица {table}: {_why(e)}")
                continue
            if _dev(cur) == link and (cur or {}).get("gateway") == via:
                continue
            argv = ["route", "replace", "default", *(["via", via] if via else []), "dev", link, "table", str(table)]
            if self._ip(argv, budget, failed, f"маршрут таблицы {table} в {link}"):
                log.info("политика маршрутизации: маршрут таблицы %d — в %s", table, link)
        if before is not None:
            gone = {s for s, _l, _v in before.slots} - {s for s, _l, _v in image.slots}
            for s in sorted(gone):
                self._flush(image.table + s, budget, failed)
        return failed.lines

    def _drop_rules(self, rules: Iterable[dict[str, Any]], budget: _Budget, failed: _Out) -> None:
        for r in rules:
            argv = _del_argv(r)
            if self._ip(["rule", "del", *argv], budget, failed, f"снятие правила {' '.join(argv)}"):
                log.info("политика маршрутизации: правило снято — %s", " ".join(argv))

    def _flush(self, table: int, budget: _Budget, failed: _Out) -> None:
        if self._ip(["route", "flush", "table", str(table)], budget, failed, f"очистка таблицы {table}"):
            log.info("политика маршрутизации: таблица %d очищена", table)

    def _ip(self, argv: list[str], budget: _Budget, failed: _Out, what: str) -> bool:
        """`ip …` в пределах бюджета; отказ — строкой в `failed`, True — выполнено."""
        timeout = budget.timeout()
        if timeout <= 0:
            failed.add(f"{what}: время постановки вышло")
            return False
        try:
            self._host.run(["ip", *argv], timeout=timeout)
            return True
        except ApiError as e:
            failed.add(f"{what}: {_why(e)}")
            return False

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
            raise ApiError("timeout", {"why": "budget"})
        done = self._host.run(["ip", "-j", *argv], timeout=timeout, ok=ok)
        if done.code != 0:
            return []
        if len(done.out) > OUT_MAX:
            raise ApiError("failed", {"cmd": "ip", "why": "output"})
        try:
            got = json.loads(done.out or "[]")
        except ValueError:
            raise ApiError("failed", {"cmd": "ip", "why": "output"}) from None
        return got if isinstance(got, list) else []


def _dev(route: dict[str, Any] | None) -> IfName | None:
    dev = (route or {}).get("dev")
    return IfName(dev) if isinstance(dev, str) and _is(IfName, dev) else None


def _is(kind: object, value: object) -> bool:
    return SHAPES[kind](value)


def _why(e: ApiError) -> str:
    """Отказ команды хоста — словом: хвост вывода программы, иначе причина, иначе код."""
    data = e.data or {}
    return str(data.get("tail") or data.get("why") or e.name).strip()
