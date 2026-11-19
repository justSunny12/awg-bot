"""liveness.py — машина живости постоянного линка AWG одной стороны: окно над счётчиком приёма, проба по подозрению.

Счётчик `rx` интерфейса читает вызывающий каждый такт (5 с); keepalive второй стороны идёт в 25–35 с, тишина ≥
`suspect_s` — подозрение: проба по каналу (`ping`) трижды через `PROBE_EVERY`; ответа нет `probe_s` — «недоступна»
с момента `t0`. Любой признак жизни (рост `rx`, слово по каналу, `pong` со своим нонсом) — снова «жива»; слово после
«недоступна» — «снова на связи» отдаёт ближайший такт. Такт с непрочитанным счётчиком (`rx = None`, «не узнать») — не
тишина и не жизнь: подозрения и «недоступна» он не даёт; начатые пробы досылает, «снова на связи» по слову отдаёт, как
любой такт. Такт и слова приходят из разных потоков: у объекта свой замок,
шаг и слово исполняются целиком. Память на диск не пишется: окно начинается заново с процессом.

Помощники монотонных отметок в базе (`mono_*`) сюда не входят:
это не форма провода: сроки в базе — у движка автоматов резерва (`Due`), сроки в памяти — у своего модуля.
"""
from __future__ import annotations

import secrets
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
    """Один такт. `rx = None` — счётчик не прочитан (не тишина и не жизнь): ни подозрения, ни «недоступна»; начатые
    пробы досылаются, «снова на связи» по слову, пришедшему после «недоступна», отдаётся."""
    with lv.lock:
        return _step(lv, now, rx, suspect_s=suspect_s, probe_s=probe_s)


def ping(lv: Liveness, now: float) -> str:
    """Новый нонс пробы (16 hex); вызывающий шлёт его словом `ping`."""
    with lv.lock:
        lv.pings += 1
        lv.last_ping = now
        lv.nonce = secrets.token_hex(8)
        return lv.nonce


def pong(lv: Liveness, now: float, nonce: str) -> bool:
    """Ответ на пробу: свой нонс — признак жизни (`True`); чужой — нет."""
    with lv.lock:
        if nonce and nonce == lv.nonce:
            word(lv, now)
            return True
        return False


def word(lv: Liveness, now: float) -> None:
    """Любое слово второй стороны — признак жизни."""
    # после «недоступна» состояние здесь не меняется: «снова на связи» со всеми отметками отдаёт ближайший такт
    with lv.lock:
        lv.last_life = now
        if lv.state == "down":
            lv.pending_up = True
        else:
            lv.state, lv.pings = "ok", 0


def alive(lv: Liveness, now: float) -> LiveStep:
    """Признак жизни: `up` — если линк был «недоступна»."""
    with lv.lock:
        lv.last_life = now
        was = lv.state
        lv.state, lv.pings = "ok", 0
        return "up" if was == "down" else ""


def _step(lv: Liveness, now: float, rx: int | None, *, suspect_s: int, probe_s: int) -> LiveStep:
    # замок держит весь шаг: слово, пришедшее посреди «подозрение → недоступна», иначе затёрло бы состояние на «ok»
    # после того, как шаг уже вернул «down», и «снова на связи» не наступило бы никогда
    if lv.last_life == 0.0:
        lv.last_life = now
    if lv.pending_up:
        lv.pending_up = False
        if rx is not None:
            lv.last_rx = rx
        return alive(lv, now)
    if rx is None:
        # не узнать ≠ нет: по непрочитанному счётчику подозрение не начинается и «недоступна» не наступает; начатые
        # пробы идут своим чередом (ответ на них — слово по каналу, счётчик для него не нужен). Тишина, накопленная
        # до него, остаётся: прочитанный счётчик без роста продолжит с того места, где машина стояла
        if lv.state == "suspect" and lv.pings < PROBE_COUNT and now - lv.last_ping >= PROBE_EVERY:
            ping(lv, now)
            return "ping"
        return ""
    if rx != lv.last_rx:
        if lv.last_rx >= 0 and rx > lv.last_rx or lv.last_rx < 0:
            lv.last_rx = rx
            return alive(lv, now)
        lv.last_rx = rx                                # счётчик обнулился (переподнятие) — не жизнь, но и не тишина
    silence = now - lv.last_life
    if lv.state == "ok":
        if silence >= suspect_s:
            lv.state, lv.since, lv.pings, lv.last_ping = "suspect", now, 0, 0.0
            ping(lv, now)
            return "ping"
        return ""
    if lv.state == "suspect":
        if now - lv.since >= probe_s:
            lv.state, lv.t0 = "down", now
            return "down"
        if lv.pings < PROBE_COUNT and now - lv.last_ping >= PROBE_EVERY:
            ping(lv, now)
            return "ping"
        return ""
    return ""                                          # down: ждём жизни


__all__ = ["LiveStep", "Liveness", "PROBE_COUNT", "PROBE_EVERY", "State", "alive", "ping", "pong", "step", "word"]
