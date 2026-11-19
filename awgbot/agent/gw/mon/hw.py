"""hw.py — железо платы для показа и для серий монитора: температура, слово питания, SMART, ядра без модуля AWG,
модуль AWG.

Факты железа — `health.hardware()` (один ответ на замер). Модуль AWG меняется руками и редко: строка модуля
(`health.awg_module()`) и тег сборки (`host.awg_gen().module_built`) берутся из кэша процесса до `STATIC_TTL_S`;
«обновить сейчас» кэш сбрасывает. Служба хоста не ответила (перезапуск при обновлении, занята) — это «не узнать», а
не «модуля нет»: такой ответ в кэш не кладётся, иначе пустая строка прожила бы в панели до конца срока кэша.

Слово питания (биты прошивки платы): нижние — «прямо сейчас», верхние — «случалось с загрузки». Тревогу питания
двигают только недонапряжение, ограничение частоты и троттлинг сейчас (`POWER_BITS`); мягкий предел температуры
показывается, но тревоги питания не даёт — его стережёт своя серия температуры.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Final

from awgbot.agent.gw.mon._host import Host
from awgbot.agent.gw.mon.model import Check, Hardware, Module, Note, ThrottleCode, Token
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Hardware as HostHardware
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.mon")

STATIC_TTL_S: Final = 45 * 60                    # модуль AWG — из кэша не дольше
NOW_BITS: Final[tuple[tuple[int, ThrottleCode], ...]] = (
    (0, "under_voltage"), (1, "freq_capped"), (2, "throttled"), (3, "soft_temp_limit"))
EVER_BITS: Final[tuple[tuple[int, ThrottleCode], ...]] = (
    (16, "under_voltage"), (17, "freq_capped"), (18, "throttled"), (19, "soft_temp_limit"))
POWER_BITS: Final[frozenset[ThrottleCode]] = frozenset({"under_voltage", "freq_capped", "throttled"})
_EMPTY: Final = Module(version="", srcversion="", tag="")


def throttle_codes(word: int | None, bits: tuple[tuple[int, ThrottleCode], ...]) -> tuple[ThrottleCode, ...]:
    if word is None:
        return ()
    return tuple(code for bit, code in bits if word & (1 << bit))


@dataclass(frozen=True)
class Read:
    """Железо одного замера: для показа (`shown`) и сырое слово питания для серии (`None` — не узнать или платы со
    словом питания нет)."""
    shown: Hardware
    throttled: int | None
    kernels_missing: int | None


class Static:
    """Кэш модуля AWG процесса."""

    def __init__(self, *, host: Host, health: health_api.Api, monotonic: Callable[[], float]) -> None:
        self._host: Final = host
        self._health: Final = health
        self._monotonic: Final = monotonic
        self._lock: Final = threading.Lock()
        self._cached: tuple[float, Module] | None = None

    def drop(self) -> None:
        with self._lock:
            self._cached = None

    def module(self) -> Module:
        with self._lock:
            got = self._cached
        if got is not None and self._monotonic() - got[0] < STATIC_TTL_S:
            return got[1]
        try:
            mod = self._health.awg_module()
            tag = str(self._host.awg_gen().module_built or "")
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: модуль AWG не прочитан: %s", e)
            return got[1] if got is not None else _EMPTY
        fresh = Module(version=str(mod.version)[:64], srcversion=str(mod.srcversion)[:64], tag=tag[:64])
        with self._lock:
            self._cached = (self._monotonic(), fresh)
        return fresh


def read(health: health_api.Api, static: Static, *, hostname: str, at: Moment) -> Read:
    """Железо сейчас; `health` не ответил вовсе — все величины «не узнать»."""
    try:
        h: HostHardware | None = health.hardware()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: железо не прочитано: %s", e)
        h = None
    module = static.module()
    if h is None:
        return Read(shown=Hardware(hostname=hostname[:64], temp_mc=None, throttled_now=(), throttled_ever=(),
                                   smart=None, kernels_total=None, kernels_missing=(), module=module, at=at),
                    throttled=None, kernels_missing=None)
    names: tuple[Token, ...] = tuple(str(n)[:64] for n in h.missing_names)[:16]
    shown = Hardware(hostname=hostname[:64], temp_mc=h.temp_mc, throttled_now=throttle_codes(h.throttled, NOW_BITS),
                     throttled_ever=throttle_codes(h.throttled, EVER_BITS), smart=h.smart,
                     kernels_total=h.kernels_total, kernels_missing=names, module=module, at=at)
    return Read(shown=shown, throttled=h.throttled, kernels_missing=h.kernels_missing)


def module_check(r: Read) -> Check:
    """Модуль AWG во всех установленных ядрах: ядро без модуля — перезагрузка в него оставит шлюз без туннелей."""
    total = r.shown.kernels_total
    if total is None or r.kernels_missing is None:
        return Check("module", None, note=Note("unread"))
    if not r.kernels_missing:
        return Check("module", True, note=Note("all", number=total))
    return Check("module", False, note=Note("missing", names=r.shown.kernels_missing, number=total))


def power_now(r: Read) -> tuple[ThrottleCode, ...] | None:
    """Что сейчас с питанием для серии: коды недонапряжения, частоты и троттлинга; `None` — не узнать."""
    if r.throttled is None:
        return None
    return tuple(c for c in throttle_codes(r.throttled, NOW_BITS) if c in POWER_BITS)


__all__ = ["EVER_BITS", "NOW_BITS", "POWER_BITS", "Read", "STATIC_TTL_S", "Static", "module_check", "power_now",
           "read", "throttle_codes"]
