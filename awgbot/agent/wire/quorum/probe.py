"""probe.py — датаграмма пробы кворума внутри туннеля зонда на порт ответчика: форма, разбор, потолки.

    проба  {"q":5, "l":"a", "g":4, "n":"a1", "e":12, "w":"see", "s":48213}
    ответ  {"q":5, "l":"a", "g":4, "e":12, "r":"lead", "s":48213, "y":2, "v":3,
            "i":{"hs":37, "flow":true, "at":"2026-11-02T14:07:10+03:00"}}

`n` — узел; ответчик сверяет его с адресом источника (`addrs.node_of_addr`), иначе пробу не считает. `w` — взгляд
голосующего до этой пробы, `e` — известная ему эпоха, `s` — номер пробы. `r` — роль ответчика; `y`, `v` — счёт
лидера; `i` — справка: устройств на связи (по правилу «на связи» `traffic`, зонды не в счёте), идёт ли трафик
(рост приёма за 90 с), когда снята. Мусор, лишние байты, чужая метка формы `q` — `None`: подписи поверх туннеля нет,
подделка без ключа зонда невозможна, повтор отсекает AWG. Метка формы — одна (`Q`), стороны одной линии.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Literal

from awgbot.agent.wire.quorum.nodes import Side

MAX_DGRAM: Final = 512
Q: Final = 5                              # метка формы датаграммы

# see — вижу лидера; sus — пропуск ответа; uns — не вижу дольше T_no; new — ответов ещё не было; held — «вижу»,
# но держу обязательство «нет» (`agent/quorum`)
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

    def encode(self) -> bytes:
        """Датаграмма ASCII не длиннее `MAX_DGRAM`."""

    @classmethod
    def parse(cls, data: bytes) -> "Probe | None":
        """Не по форме — `None`."""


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

    def encode(self) -> bytes: ...

    @classmethod
    def parse(cls, data: bytes) -> "Reply | None": ...


__all__ = ["MAX_DGRAM", "Probe", "ProbeInfo", "Q", "Reply", "Role", "View"]
