"""core.py — сторона хоста модуля channels.telegram над клиентом службы хоста.

Токен — содержимым безымянного файла (`0600`, дескриптор с начала): не в аргументе вызова, не в
окружении и не в журнале. Дескриптор закрывается после вызова: провод отдаёт службе хоста свою копию.
"""
from __future__ import annotations

import functools
import os
import tempfile
from typing import Callable, Final, ParamSpec, TypeVar

from awgbot.agent.channels.telegram._host import Refused, Settle
from awgbot.agent.kernel.host import HostClient, HostRefused, api_error
from awgbot.core.fw import api as fw_api
from awgbot.core.unit import api as unit_api
from awgbot.proto.types import Fd

ADAPTER: Final = "telegram"
SEEN_SET: Final = "tg_seen4"

P = ParamSpec("P")
R = TypeVar("R")


def _refused(fn: Callable[P, R]) -> Callable[P, R]:
    """Отказ службы хоста — `Refused` стороны хоста модуля."""
    @functools.wraps(fn)
    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return fn(*args, **kwargs)
        except HostRefused as e:
            raise Refused(e.refusal.code, e.refusal.why, api_error(e.refusal)) from None
    return call


class Core:
    def __init__(self, host: HostClient) -> None:
        self._unit: Final = host.of("unit", unit_api.Api)
        self._fw: Final = host.of("fw", fw_api.Api)

    @_refused
    def adapter_put(self, token: str) -> bool:
        with tempfile.TemporaryFile() as tmp:
            os.fchmod(tmp.fileno(), 0o600)
            tmp.write(token.encode("ascii", errors="replace"))
            tmp.flush()
            tmp.seek(0)
            return bool(self._unit.adapter_put(ADAPTER, Fd(tmp.fileno())).prev)

    @_refused
    def adapter_settle(self, accepted: bool) -> Settle:
        return self._unit.adapter_settle(ADAPTER, accepted)

    @_refused
    def adapter_off(self) -> bool:
        return bool(self._unit.adapter_off(ADAPTER))

    @_refused
    def seen(self) -> tuple[tuple[str, int], ...]:
        return tuple((str(c.addr), int(c.packets)) for c in self._fw.host_counters(SEEN_SET))


__all__ = ["Core"]
