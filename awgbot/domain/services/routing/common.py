"""
common.py — общее для переходников пакета: журнал и тексты — те же объекты, что у
модуля маршрутизации агента.
"""

from __future__ import annotations

from awgbot.agent.routing._texts import (_TXT_RT_INFRA_BAD, _TXT_RT_SRC_DOWN, _TXT_RT_SRC_GONE,  # noqa: F401
                                         _TXT_RT_SRC_OK, _TXT_RT_SRC_STALE)
from awgbot.agent.routing.live import log  # noqa: F401  — журнал прежнего пакета
