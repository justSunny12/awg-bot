"""liveness.py — машина живости постоянного линка AWG одной стороны: окно над счётчиком приёма, проба по подозрению.

Счётчик `rx` интерфейса читает вызывающий каждый такт (5 с); keepalive второй стороны идёт в 25–35 с, тишина ≥
`suspect_s` — подозрение: проба по каналу (`ping`) трижды через `PROBE_EVERY`; ответа нет `probe_s` — «недоступна»
с момента `t0`. Любой признак жизни (рост `rx`, слово по каналу, `pong` со своим нонсом) — снова «жива»; слово после
«недоступна» — «снова на связи» отдаёт ближайший такт. Такт и слова приходят из разных потоков: у объекта свой замок,
шаг и слово исполняются целиком. Память на диск не пишется: окно начинается заново с процессом.

Помощники монотонных отметок в базе (`mono_*`) сюда не входят:
это не форма провода — `awgbot/common/mono.py`.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Final, Literal

PROBE_EVERY: Final = 5
PROBE_COUNT: Final = 3

State = Literal["ok", "suspect", "down"]
LiveStep = Literal["", "ping", "down", "up"]     # что делать вызывающему после шага: ничего / пробу / «недоступна» /
                                                 # «снова на связи»


@dataclass
class Liveness:
    """Память одной стороны линка. Поля — как у прежней машины; меняют их только функции ниже."""
    state: State = "ok"
    last_rx: int = -1
    last_life: float = 0.0
    since: float = 0.0                           # начало подозрения
    t0: float = 0.0                              # момент «недоступна»
    pings: int = 0
    last_ping: float = 0.0
    nonce: str = ""
    pending_up: bool = False
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)


def step(lv: Liveness, now: float, rx: int | None, *, suspect_s: int, probe_s: int) -> LiveStep:
    """Один такт. `rx = None` — счётчик не прочитан (не тишина и не жизнь)."""


def ping(lv: Liveness, now: float) -> str:
    """Новый нонс пробы (16 hex); вызывающий шлёт его словом `ping`."""


def pong(lv: Liveness, now: float, nonce: str) -> bool:
    """Ответ на пробу: свой нонс — признак жизни (`True`); чужой — нет."""


def word(lv: Liveness, now: float) -> None:
    """Любое слово второй стороны — признак жизни."""


def alive(lv: Liveness, now: float) -> LiveStep:
    """Признак жизни: `up` — если линк был «недоступна»."""


__all__ = ["LiveStep", "Liveness", "PROBE_COUNT", "PROBE_EVERY", "State", "alive", "ping", "pong", "step", "word"]
