"""_state.py — состояние переезда, поколение AmneziaWG и подготовка второго интерфейса.

Прежде второй интерфейс заводили руками в настройках, и рычаг появлялся только после этого: о самой возможности
человек узнавал, лишь если уже знал. Теперь его заводит подготовка (`peers.iface_define`): интерфейс записан
строкой `peers`, модули узнают его чтением `peers.ifaces()` сразу — перезапуск службы для начала переезда не
нужен, своих настроек интерфейса у модуля нет.

Переезд, затеянный сменой ядра, — окно, заведённое подготовкой, пока поставка несла поколение новее основного
интерфейса: цель записывает в файл поколения хоста сама подготовка, и только она. Включение цели не трогает: окно,
поднятое прежней поставкой, обновление на новое поколение не перенацеливает — интерфейс заведён скриптом прежней
поставки, и финал, поднявший бы поколение, соврал бы. Такой переезд нельзя ни подменить своим, ни отменить, ни
догнать следующим обновлением: двойники рождены под конкретное поколение, и цель у переезда одна.
"""
from __future__ import annotations

import logging
import re
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import IF_CANDIDATES, failed, main, prefix_of, window
from awgbot.agent.migration.model import (BLOCKED, NO_NAME, PORT, SCRIPT, SUBNET, Blocked, Generation, MigrationState,
                                          Prepared, PreparePreview, Stage)
from awgbot.agent.peers.model import Defined, Head
from awgbot.common import version
from awgbot.core.host.model import AwgGen
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Moment, Port

log = logging.getLogger("awgbot.agent.migration")

_PREFIX: Final = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})")


# ── поколение ────────────────────────────────────────────────────────────────

def supply(c: Ctx) -> version.Supply:
    return version.supply(c.lock)


def generation(c: Ctx) -> Generation:
    g = c.host.awg_gen()
    s = supply(c)
    return Generation(applied=int(g.applied), target=int(s.generation),
                      pending=bool(s.generation) and int(s.generation) > int(g.applied))


def driven_target(g: AwgGen) -> int | None:
    """Цель переезда, затеянного сменой ядра; `None` — переезд затеян кнопкой."""
    return int(g.target) if g.target is not None and int(g.target) > int(g.applied) else None


def running(c: Ctx) -> bool:
    return c.store.running() and window(c) is not None


def driven(c: Ctx) -> int | None:
    """Идёт переезд, затеянный сменой ядра, — его цель; иначе `None` (файл поколения читается только тогда)."""
    if not running(c):
        return None
    return driven_target(c.host.awg_gen())


# ── состояние ────────────────────────────────────────────────────────────────

def blocked(c: Ctx) -> tuple[Blocked | None, int | None]:
    """Почему переезд по кнопке сейчас не затеять — кодом, и цель переезда сменой ядра."""
    target = driven(c)
    if target is not None:
        return "generation", target
    if running(c):
        return "running", None
    if window(c) is not None:
        return "prepared", None
    return None, None


def state(c: Ctx) -> MigrationState:
    win = window(c)
    on = c.store.running() and win is not None
    stage: Stage = "running" if on else "prepared" if win is not None else "off"
    why, target = blocked(c)
    at = c.store.restart_at()
    return MigrationState(stage=stage, blocked=why, interface=str(win.name) if win is not None else "",
                          generation=target, restart=c.store.restart(), restart_at=Moment(at) if at else None)


def refuse_blocked(c: Ctx) -> None:
    why, target = blocked(c)
    if why == "generation":
        raise failed(BLOCKED, blocked=why, generation=target)
    if why is not None:
        raise failed(BLOCKED, blocked=why)


# ── подготовка ───────────────────────────────────────────────────────────────

def _free_name(c: Ctx, heads: list[Head]) -> str:
    busy = {str(main(c).name)} | {str(h.name) for h in heads}
    return next((n for n in IF_CANDIDATES if n not in busy), "")


def _used(c: Ctx, heads: list[Head]) -> set[str]:
    """Префиксы подсетей, занятых конфигами каталога AWG и интерфейсами сервера."""
    out = {prefix_of(str(a)) for h in heads for a in h.addrs}
    return out | {prefix_of(str(i.subnet)) for i in c.peers.ifaces()}


def free_subnet(c: Ctx, heads: list[Head]) -> str:
    """Первые три октета подсети, которой нет ни в одном конфиге AWG: следующая после основной."""
    m = _PREFIX.fullmatch(prefix_of(str(main(c).subnet)))
    if m is None:
        return ""
    a, b, d = (int(x) for x in m.groups())
    used = _used(c, heads)
    for step in range(1, 10):
        if b + step > 255:
            break
        cand = f"{a}.{b + step}.{d}"
        if cand not in used:
            return cand
    return ""


def _prefix_ok(prefix: str) -> bool:
    m = _PREFIX.fullmatch(prefix)
    return m is not None and all(int(x) <= 255 for x in m.groups())


def _ports(heads: list[Head], c: Ctx) -> set[int]:
    m = main(c)
    out = {int(h.port) for h in heads if h.port is not None}
    return out | {int(p) for p in (m.port, m.declared) if p is not None}


def _listened(c: Ctx, port: int) -> bool:
    """Слушает ли порт кто-то на хосте; не узнать — «нет» (последнее слово — за подготовкой у службы хоста)."""
    if c.listeners is None:
        return False
    try:
        return c.listeners.port_busy(Port(port)) is not None
    except (HostRefused, ApiError) as e:
        log.info("подготовка второго интерфейса: занятость порта %s не узнана: %s", port, e)
        return False


def _port_taken(c: Ctx, heads: list[Head], port: int) -> bool:
    return not 1 <= port <= 65535 or port in _ports(heads, c) or _listened(c, port)


def prepare_preview(c: Ctx, port: int | None) -> PreparePreview:
    m = main(c)
    heads = c.peers.heads()
    free = port is None or not _port_taken(c, heads, int(port))
    now = m.port if m.port is not None else m.declared
    return PreparePreview(interface=str(m.name), port=None if port is None else Port(int(port)), port_free=free,
                          subnet_prefix=free_subnet(c, heads), now_port=now, now_subnet_prefix=prefix_of(str(m.subnet)))


def _aim(c: Ctx) -> AwgGen | None:
    """Цель поколения окна — до подъёма интерфейса: запись после подъёма при отказе оставила бы окно без цели, а
    повторить подготовку уже нельзя (окно есть), снять же заведённый конфиг нечем. Цель задаётся целиком: поставка
    новее основного интерфейса — она, иначе цели нет (залежалую, от сорвавшейся подготовки, это снимает). Без
    манифеста поставка поколением не управляет — файл не читается и не пишется. Не прочитан — отказ как есть:
    «не узнать» — не «нет», интерфейс не заводится. Ответ — прежнее содержимое, если запись была."""
    s = supply(c)
    if not s.generation:
        return None
    g = c.host.awg_gen()
    want = int(s.generation) if int(s.generation) > int(g.applied) else None
    if g.target == want:
        return None
    c.host.awg_gen_put(int(g.applied), want)
    if want is not None:
        log.info("переезд: цель — поколение AmneziaWG %s (основной интерфейс — %s)", want, g.applied)
    return g


def _unaim(c: Ctx, was: AwgGen) -> None:
    """Интерфейс не завёлся — цель как была. Не вернулась — строка журнала: цель без окна безвредна (переезд
    сменой ядра — только идущий), следующая подготовка её перепишет."""
    try:
        c.host.awg_gen_put(int(was.applied), None if was.target is None else int(was.target))
    except (HostRefused, ApiError) as e:
        log.warning("переезд: цель поколения AmneziaWG не возвращена (%s): %s", was.target, e)


def _define(c: Ctx, name: str, prefix: str, port: int | None) -> Defined:
    try:
        return c.peers.iface_define(IfName(name), prefix, None if port is None else Port(int(port)))
    except HostRefused as e:
        r = e.refusal
        raise failed(SCRIPT, op=r.op, code=r.code, cause=r.why, detail=r.detail) from None
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == SCRIPT:
            raise failed(SCRIPT, end=e.data.get("end", ""), ran_why=e.data.get("ran_why", ""),
                         detail=e.data.get("detail", "")) from None
        raise


def prepare(c: Ctx, port: int | None, subnet_prefix: str) -> Prepared:
    refuse_blocked(c)
    heads = c.peers.heads()
    if port is not None and _port_taken(c, heads, int(port)):
        raise failed(PORT)
    name = _free_name(c, heads)
    if not name:
        raise failed(NO_NAME)
    if subnet_prefix:
        if not _prefix_ok(subnet_prefix) or subnet_prefix in _used(c, heads):
            raise failed(SUBNET)
        prefix = subnet_prefix
    else:
        prefix = free_subnet(c, heads)
        if not prefix:
            raise failed(SUBNET)
    was = _aim(c)
    try:
        made = _define(c, name, prefix, port)
    except Exception:
        if was is not None:
            _unaim(c, was)
        raise
    got = made.iface.port if made.iface.port is not None else port
    if got is None:
        got = c.peers.params(IfName(name)).port
    if got is None:
        raise failed(SCRIPT, end="ok", ran_why="", detail="")
    log.info("переезд: поднят %s (%s.0/24, порт %s)", name, prefix, got)
    return Prepared(interface=IfName(name), port=Port(int(got)), subnet_prefix=prefix)


__all__ = ["blocked", "driven", "driven_target", "free_subnet", "generation", "prepare", "prepare_preview",
           "refuse_blocked", "running", "state", "supply"]
