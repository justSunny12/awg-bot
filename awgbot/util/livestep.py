"""livestep — машина живости постоянного линка и помощники монотонных отметок
переехали в `awgbot/common/livestep.py` (только стандартная библиотека: её
крутят обе роли). Здесь — прежнее имя для импортов прежнего процесса и тестов:
те же объекты, не копии; уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.common.livestep import (MONO_SANE_S, PROBE_COUNT, PROBE_EVERY, Liveness, alive, mono_boot_lost, mono_due,
                                    mono_expired, mono_since, ping, pong, step, word)
from awgbot.common.livestep import _step  # noqa: F401

__all__ = ["MONO_SANE_S", "PROBE_COUNT", "PROBE_EVERY", "Liveness", "alive", "mono_boot_lost", "mono_due",
           "mono_expired", "mono_since", "ping", "pong", "step", "word"]
