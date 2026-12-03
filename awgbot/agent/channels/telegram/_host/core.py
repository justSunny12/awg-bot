"""core.py — сторона хоста модуля channels.telegram над клиентом службы хоста.

Токен — содержимым безымянного файла (`0600`, дескриптор с начала): не в аргументе вызова, не в
окружении и не в журнале. Дескриптор закрывается после вызова: провод отдаёт службе хоста свою копию.
"""
from __future__ import annotations

import functools
import os
import tempfile
from typing import Callable, Final, ParamSpec, TypeVar

from awgbot.agent.channels.telegram._host import Refused, Settle, Unsure
from awgbot.agent.kernel.host import HostClient, HostRefused, api_error
from awgbot.core.unit import api as unit_api
from awgbot.core.unit.model import FileState, UnitName
from awgbot.proto.types import Fd

ADAPTER: Final = "telegram"
UNIT: Final[UnitName] = "awg-bot.service"          # юнит части бота — тот, что служба хоста включает адаптером
# состояния файла юнита, при которых `systemctl is-enabled` отвечает нулём (так юнит судит и служба хоста)
ENABLED: Final[frozenset[FileState]] = frozenset({"enabled", "enabled-runtime", "static", "indirect", "generated",
                                                  "transient", "alias"})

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

    @_refused
    def adapter_put(self, token: str) -> bool:
        with tempfile.TemporaryFile() as tmp:
            os.fchmod(tmp.fileno(), 0o600)
            tmp.write(token.encode("ascii", errors="replace"))
            tmp.flush()
            tmp.seek(0)
            return bool(self._unit.adapter_put(ADAPTER, Fd(tmp.fileno())).prev)

    @_refused
    def adapter_on(self) -> None:
        self._unit.adapter_on(ADAPTER)

    @_refused
    def adapter_settle(self, accepted: bool) -> Settle:
        return self._unit.adapter_settle(ADAPTER, accepted)

    @_refused
    def adapter_off(self) -> bool:
        return bool(self._unit.adapter_off(ADAPTER))

    @_refused
    def adapter_enabled(self) -> bool | Unsure:
        got = self._unit.state(UNIT)
        if got.file_state == "":
            # служба хоста пустым полем говорит и «systemd молчит», и «слово вне перечня»: ответил ли systemd вовсе —
            # видно по активности юнита
            return "silent" if got.active == "" else "strange"
        return got.file_state in ENABLED


__all__ = ["Core"]
