"""manual.py — запись меняет человек: API нет, автоматический переезд невозможен.

Чтение — у авторитетного сервера зоны, чтобы факт смены был виден и в этом режиме; правка — явный отказ
`not_supported`.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.reserve.record.api import Http
from awgbot.agent.reserve.record.dnsapi.common import AuthRead, Deadline, read_auth
from awgbot.agent.reserve.record.model import DnsApiError, DnsConf
from awgbot.agent.reserve.res.model import Provider
from awgbot.proto.types import Addr4

# запись меняет человек: срок, который ему дан (как шаг записи переезда кнопкой — `RECORD_WAIT_S`)
APPLY_S: Final = 1800


class Manual:
    id: Provider = "manual"
    apply_s: int = APPLY_S

    def __init__(self, http: Http, auth: AuthRead, monotonic: Callable[[], float]) -> None:
        self._auth: Final = auth
        self._monotonic: Final = monotonic

    def read(self, conf: DnsConf) -> Addr4:
        return read_auth(self._auth, conf, Deadline(self._monotonic))

    def put(self, conf: DnsConf, ip: Addr4) -> None:
        raise DnsApiError("not_supported")

    def check(self, conf: DnsConf) -> Addr4:
        return self.read(conf)


__all__ = ["APPLY_S", "Manual"]
