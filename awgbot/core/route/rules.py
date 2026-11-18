"""rules.py — образ политики маршрутизации транзита и правила `ip rule` в виде ядра.

Образ — таблица и метка фичи, несущий линк, слоты, адрес второй стороны линка пары;
отсюда — какие правила и маршруты он ведёт и какие правила ядра — наши (по форме).
Своими считаются правила по метке с маской вида `0xM/0xM`, где метка и таблица
отвечают друг другу (метка фичи → таблица фичи, бит слота → таблица слота), и
правило линка пары (`iif awgpair` в таблицу фичи). Чужие правила, даже ведущие в те
же таблицы (правило зоны резерва `iif awggr-h`, приоритет 150), не наши.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from awgbot.core.route._res import PAIR_LINK
from awgbot.core.route.model import SLOT_MAX, SLOT_MIN, TABLE_MAX, TABLE_MIN, PolicyPart
from awgbot.proto.types import SHAPES, Addr4, IfName

RFPEER_PREF: Final = 151                       # приоритет правила линка пары (150 — правило зоны резерва)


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
        if active is not None and not is_shape(IfName, active):
            raise ValueError("линк")
        if rfpeer is not None and not is_shape(Addr4, rfpeer):
            raise ValueError("адрес линка пары")
        out: list[tuple[int, str, str | None]] = []
        for item in slots if isinstance(slots, list) else ():
            if not (isinstance(item, list) and len(item) == 3):
                raise ValueError("слот")
            s, link, via = item
            if type(s) is not int or not SLOT_MIN <= s <= SLOT_MAX or not is_shape(IfName, link) \
                    or (via is not None and not is_shape(Addr4, via)):
                raise ValueError("слот")
            out.append((s, link, via))
        return cls(table, mark, active, tuple(out), rfpeer)

    # что должно стоять в ядре
    def rules(self) -> list[dict[str, str]]:
        """Правила образа в виде, сравнимом с выводом `ip -j rule`."""
        out: list[dict[str, str]] = []
        if self.mark is not None:
            out.append(mark_rule(self.mark, self.table))
        for s, _link, _via in self.slots:
            out.append(mark_rule(1 << s, self.table + s))
        if self.rfpeer is not None:
            out.append(pair_rule(self.rfpeer, self.table))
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
        mark = marked(rule)
        if mark is None:
            return False
        if self.mark is not None and mark == self.mark and table == str(self.table):
            return True
        for s in range(SLOT_MIN, SLOT_MAX + 1):
            if mark == 1 << s and table == str(self.table + s):
                return True
        return False


def mark_mask(mark: int) -> str:
    """Метка с маской, как её принимает `ip rule`: маска равна метке."""
    return f"0x{mark:x}/0x{mark:x}"


def marked(rule: dict[str, Any]) -> int | None:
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


def mark_rule(mark: int, table: int) -> dict[str, str]:
    return {"fwmark": mark_mask(mark), "table": str(table)}


def pair_rule(peer4: str, table: int) -> dict[str, str]:
    return {"src": peer4, "iif": PAIR_LINK, "table": str(table), "priority": str(RFPEER_PREF)}


def matches(want: dict[str, str], have: dict[str, Any]) -> bool:
    """Правило ядра отвечает желаемому: совпадают метка с маской и таблица
    (правило по метке) или источник, входной линк и таблица (правило линка
    пары); приоритет правила по метке назначает ядро, и он не сравнивается."""
    if "iif" in want:
        return all(str(have.get(k, "")) == want[k] for k in ("src", "iif", "table"))
    return marked(have) == int(want["fwmark"].partition("/")[0], 16) and str(have.get("table", "")) == want["table"]


def rule_argv(rule: dict[str, str]) -> list[str]:
    """Аргументы `ip rule add` для желаемого правила."""
    if "iif" in rule:
        return ["from", rule["src"], "iif", rule["iif"], "lookup", rule["table"], "pref", rule["priority"]]
    return ["fwmark", rule["fwmark"], "lookup", rule["table"]]


def del_argv(have: dict[str, Any]) -> list[str]:
    """Аргументы `ip rule del` для правила ядра — ровно для него: с его приоритетом."""
    out = ["pref", str(have.get("priority", ""))]
    mark = marked(have)
    if mark is not None:
        out += ["fwmark", mark_mask(mark)]
    if have.get("src") not in (None, "all"):
        out += ["from", str(have["src"])]
    if have.get("iif"):
        out += ["iif", str(have["iif"])]
    return out + ["lookup", str(have.get("table", ""))]


def part_of(rule: dict[str, Any], table: int) -> tuple[PolicyPart, int | None]:
    """Какой части образа принадлежит правило (наше по форме): правило фичи, слота или линка пары."""
    if "iif" in rule:
        return "rfpeer", None
    mark = marked(rule) if "fwmark" in rule else None
    for s in range(SLOT_MIN, SLOT_MAX + 1):
        if mark == 1 << s and str(rule.get("table", "")) == str(table + s):
            return "slot_rule", s
    return "rule", None


def is_shape(kind: object, value: object) -> bool:
    return SHAPES[kind](value)


def dev_of(route: dict[str, Any] | None) -> IfName | None:
    dev = (route or {}).get("dev")
    return IfName(dev) if isinstance(dev, str) and is_shape(IfName, dev) else None
