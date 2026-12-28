"""hw.py — железо платы для показа и для серий монитора: температура, слово питания, SMART, ядра без модуля AWG,
модуль AWG.

Факты железа — `health.hardware()`. Статика — модуль AWG, ядра без модуля и SMART — меняется руками и редко: строка
модуля (`health.awg_module()`) и тег сборки (`host.awg_gen().module_built`), ядра и SMART берутся из кэша процесса до
`STATIC_TTL_S`; «обновить сейчас» кэш сбрасывает. Температура и слово питания — каждым замером: на них серии перегрева
и питания: в пределах срока кэша `health.hardware(static=False)` носитель и ядра не читает вовсе, по его
истечении — полное чтение; температуру такт берёт из чтения, которым `health` снял ресурсы (`health.taken()`);
ядро без модуля и SMART показываются и двигают серию так же, как прежде: не чаще раза
за срок кэша, и диск между этим не тревожится. Служба хоста не ответила (перезапуск при
обновлении, занята) — это «не узнать», а не «модуля нет», «ядер нет»: такой ответ в кэш не кладётся, иначе пустая
строка прожила бы в панели до конца срока кэша.

Слово питания (биты прошивки платы): нижние — «прямо сейчас», верхние — «случалось с загрузки». Тревогу питания
двигают только недонапряжение, ограничение частоты и троттлинг сейчас (`POWER_BITS`); мягкий предел температуры
показывается, но тревоги питания не даёт — его стережёт своя серия температуры. Слова нет (хост не одноплатник,
прочитать нечем, служба хоста не ответила) — отдельный ответ `power=None`, а не пустые коды: пустые коды значат
«ни один бит не взведён», то есть «питание в порядке», и панель так бы и сказала о хосте, где его не спрашивали.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Final, Literal

from awgbot.agent.gw.mon._host import Host
from awgbot.agent.gw.model import Check, Note, Token
from awgbot.agent.gw.mon.model import Hardware, Module, Power, ThrottleCode
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Hardware as HostHardware
from awgbot.agent.health.model import Taken
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.mon")

STATIC_TTL_S: Final = 45 * 60                    # модуль AWG, ядра, SMART — из кэша не дольше
NOW_BITS: Final[tuple[tuple[int, ThrottleCode], ...]] = (
    (0, "under_voltage"), (1, "freq_capped"), (2, "throttled"), (3, "soft_temp_limit"))
EVER_BITS: Final[tuple[tuple[int, ThrottleCode], ...]] = (
    (16, "under_voltage"), (17, "freq_capped"), (18, "throttled"), (19, "soft_temp_limit"))
POWER_BITS: Final[frozenset[ThrottleCode]] = frozenset({"under_voltage", "freq_capped", "throttled"})
_EMPTY: Final = Module(version="", srcversion="", tag="")


def throttle_codes(word: int, bits: tuple[tuple[int, ThrottleCode], ...]) -> tuple[ThrottleCode, ...]:
    return tuple(code for bit, code in bits if word & (1 << bit))


@dataclass(frozen=True)
class Read:
    """Железо одного замера: для показа и для серий (`shown`; серия питания читает то же слово — `shown.power`) и
    счёт ядер без модуля (`None` — не узнать)."""
    shown: Hardware
    kernels_missing: int | None


@dataclass(frozen=True)
class Board:
    """Статика из ответа `health.hardware()`: SMART и ядра без модуля."""
    smart: Literal["ok", "fail"] | None
    kernels_total: int | None
    kernels_missing: int | None
    missing_names: tuple[Token, ...]


_UNREAD: Final = Board(smart=None, kernels_total=None, kernels_missing=None, missing_names=())


class Static:
    """Кэш статики процесса: модуль AWG, ядра без модуля и SMART."""

    def __init__(self, *, host: Host, health: health_api.Api, monotonic: Callable[[], float]) -> None:
        self._host: Final = host
        self._health: Final = health
        self._monotonic: Final = monotonic
        self._lock: Final = threading.Lock()
        self._cached: tuple[float, Module] | None = None
        self._board: tuple[float, Board] | None = None

    def drop(self) -> None:
        with self._lock:
            self._cached = None
            self._board = None

    def due(self) -> bool:
        """Статику пора перечитать: кэша нет или срок вышел."""
        with self._lock:
            got = self._board
        return got is None or self._monotonic() - got[0] >= STATIC_TTL_S

    def board(self, h: HostHardware | None) -> Board:
        """Статика этого замера: из кэша в пределах срока, иначе из свежего ответа `h` (ядра не прочитаны — в кэш
        не идёт)."""
        now = self._monotonic()
        with self._lock:
            got = self._board
            if got is not None and now - got[0] < STATIC_TTL_S:
                return got[1]
            if h is None:
                return _UNREAD
            fresh = Board(smart=h.smart, kernels_total=h.kernels_total, kernels_missing=h.kernels_missing,
                          missing_names=tuple(str(n)[:64] for n in h.missing_names)[:16])
            if h.kernels_total is not None and h.kernels_missing is not None:
                self._board = (now, fresh)
            return fresh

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


def read(health: health_api.Api, static: Static, *, hostname: str, at: Moment, taken: Taken | None = None) -> Read:
    """Железо этого замера; `health` не ответил вовсе — температура и питание «не узнать», статика — из кэша в
    пределах срока, иначе тоже «не узнать». `taken` — чтение хоста этого же такта (`None` — `health` читает сам)."""
    try:
        h: HostHardware | None = health.hardware(static=static.due(), taken=taken)
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: железо не прочитано: %s", e)
        h = None
    module = static.module()
    board = static.board(h)
    temp, word = (None, None) if h is None else (h.temp_mc, h.throttled)
    power = None if word is None else Power(now=throttle_codes(word, NOW_BITS), ever=throttle_codes(word, EVER_BITS))
    shown = Hardware(hostname=hostname[:64], temp_mc=temp, power=power, smart=board.smart,
                     kernels_total=board.kernels_total, kernels_missing=board.missing_names, module=module, at=at,
                     fresh=True)
    return Read(shown=shown, kernels_missing=board.kernels_missing)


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
    power = r.shown.power
    if power is None:
        return None
    return tuple(c for c in power.now if c in POWER_BITS)


__all__ = ["Board", "EVER_BITS", "NOW_BITS", "POWER_BITS", "Read", "STATIC_TTL_S", "Static", "module_check",
           "power_now", "read", "throttle_codes"]
