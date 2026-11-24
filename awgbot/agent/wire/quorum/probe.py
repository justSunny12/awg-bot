"""probe.py — датаграмма пробы кворума внутри туннеля зонда на порт ответчика: форма, разбор, потолки.

    проба  {"q":5, "l":"a", "g":4, "n":"a1", "e":12, "w":"see", "s":48213}
    ответ  {"q":5, "l":"a", "g":4, "e":12, "r":"lead", "s":48213, "y":2, "v":3,
            "i":{"hs":37, "flow":true, "at":"2026-11-02T14:07:10+03:00"}}

`n` — узел; ответчик сверяет его с адресом источника (`addrs.node_of_addr`), иначе пробу не считает. `w` — взгляд
голосующего до этой пробы, `e` — известная ему эпоха, `s` — номер пробы. Необязательное `"h":1` — отметка удержания:
её ставит только голосующий второго сервера (кандидат линии), только при взгляде `see` и только пока у кандидата
нет большинства годных «нет» и нет решения; шлюз её не ставит, от узла-шлюза ответчик её не слушает. Поколение `g`
условием счёта «да» не служит (состав меняется совместным счётом, а не окном). `r` — роль ответчика; `y`, `v` — счёт
лидера; `i` — справка: устройств на связи (по правилу «на связи» `traffic`, зонды не в счёте), идёт ли трафик
(рост приёма за 90 с), когда снята. Мусор, лишние байты, чужая метка формы `q` — `None`: подписи поверх туннеля нет,
подделка без ключа зонда невозможна, повтор отсекает AWG. Метка формы — одна (`Q`), стороны одной линии.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Final, Literal

from awgbot.agent.wire.quorum.nodes import Side, parse_node

MAX_DGRAM: Final = 512
Q: Final = 5                              # метка формы датаграммы

# see — вижу лидера; sus — пропуск ответа (досылки идут с ним); uns — не вижу: третий пропуск подряд; new — ответов
# ещё не было; held — «вижу», но держу обязательство «нет» (`agent/quorum`)
View = Literal["see", "sus", "uns", "new", "held"]
# lead — ответчик несёт пользователей линии и вправе писать; fenced — несёт, но лишён кворума; follow — отъезд:
# пользователи линии у второго сервера, ответчик на своём сервере считает «да» для возврата
Role = Literal["lead", "fenced", "follow"]


@dataclass(frozen=True)
class ProbeInfo:
    """Справка ответчика: `hs` — устройств на связи; `flow` — трафик идёт; `at` — момент снятия (пусто — нет)."""
    hs: int = 0
    flow: bool = False
    at: str = ""


@dataclass(frozen=True)
class Probe:
    l: Side
    g: int
    n: str
    e: int
    w: View
    s: int
    h: bool = False                       # отметка удержания (на проводе — `"h":1`, без отметки ключа нет)

    def encode(self) -> bytes:
        """Датаграмма ASCII не длиннее `MAX_DGRAM`."""
        body: dict[str, object] = {"q": Q, "l": self.l, "g": int(self.g), "n": self.n, "e": int(self.e), "w": self.w,
                                   "s": int(self.s)}
        if self.h:
            body["h"] = 1
        return json.dumps(body, separators=(",", ":")).encode("ascii")

    @classmethod
    def parse(cls, data: bytes) -> "Probe | None":
        """Не по форме — `None` (и отметка удержания не 0 и не 1)."""
        d = _load(data)
        if d is None:
            return None
        l, n, w = d.get("l"), d.get("n"), d.get("w")
        g, e, s = _int(d.get("g"), 1, _MAX_S), _int(d.get("e"), 0, _MAX_S), _int(d.get("s"), 0, _MAX_S)
        h = _int(d.get("h", 0), 0, 1)
        if l not in ("a", "b") or w not in _VIEWS or g is None or e is None or s is None or h is None \
                or not isinstance(n, str):
            return None
        try:
            parse_node(n)
        except ValueError:
            return None
        return cls(l, g, n, e, w, s, bool(h))


@dataclass(frozen=True)
class Reply:
    l: Side
    g: int
    e: int
    r: Role
    s: int
    y: int
    v: int
    i: ProbeInfo = field(default_factory=ProbeInfo)

    def encode(self) -> bytes:
        return json.dumps({"q": Q, "l": self.l, "g": int(self.g), "e": int(self.e), "r": self.r, "s": int(self.s),
                           "y": int(self.y), "v": int(self.v),
                           "i": {"hs": int(self.i.hs), "flow": bool(self.i.flow), "at": str(self.i.at)[:_MAX_AT]}},
                          separators=(",", ":"), ensure_ascii=True).encode("ascii")

    @classmethod
    def parse(cls, data: bytes) -> "Reply | None":
        d = _load(data)
        if d is None:
            return None
        l, r = d.get("l"), d.get("r")
        g, e, s = _int(d.get("g"), 1, _MAX_S), _int(d.get("e"), 0, _MAX_S), _int(d.get("s"), 0, _MAX_S)
        y, v = _int(d.get("y"), 0, 255), _int(d.get("v"), 0, 255)
        if l not in ("a", "b") or r not in _ROLES or g is None or e is None or s is None or y is None or v is None:
            return None
        return cls(l, g, e, r, s, y, v, _info(d.get("i")))


_MAX_S: Final = 2 ** 31 - 1
_MAX_AT: Final = 32
_VIEWS: Final = ("see", "sus", "uns", "new", "held")
_ROLES: Final = ("lead", "fenced", "follow")


def _int(v: object, lo: int, hi: int) -> int | None:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        return None
    return v


def _info(d: object) -> ProbeInfo:
    if not isinstance(d, dict):
        return ProbeInfo()
    hs = _int(d.get("hs"), 0, 10 ** 6)
    at = d.get("at")
    return ProbeInfo(hs=hs or 0, flow=bool(d.get("flow")), at=at[:_MAX_AT] if isinstance(at, str) else "")


def _load(data: bytes) -> dict[str, object] | None:
    if not data or len(data) > MAX_DGRAM:
        return None
    try:
        d = json.loads(bytes(data).decode("ascii"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(d, dict) or _int(d.get("q"), Q, Q) is None:
        return None
    return d


__all__ = ["MAX_DGRAM", "Probe", "ProbeInfo", "Q", "Reply", "Role", "View"]
