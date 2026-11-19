"""duckdns.py — DuckDNS (`https://www.duckdns.org/update?domains=…&token=…&ip=…`).

API чтения у DuckDNS нет — нынешнее значение читается у авторитетного сервера зоны. Проверка токена — обновление
тем же адресом, что стоит сейчас.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.reserve.record.api import Http
from awgbot.agent.reserve.record.dnsapi.common import (AuthRead, Calls, Deadline, ipv4, need_token, read_auth,
                                                         refusal_status)
from awgbot.agent.reserve.record.model import DnsApiError, DnsConf
from awgbot.agent.reserve.res.model import Provider
from awgbot.proto.types import Addr4

URL: Final = "https://www.duckdns.org/update"
SUFFIX: Final = ".duckdns.org"
# срок доставки правки на авторитетные серверы: официальной цифры нет, TTL записи — 60 с
APPLY_S: Final = 300


class DuckDns:
    id: Provider = "duckdns"
    apply_s: int = APPLY_S

    def __init__(self, http: Http, auth: AuthRead, monotonic: Callable[[], float]) -> None:
        self._http: Final = http
        self._auth: Final = auth
        self._monotonic: Final = monotonic

    def read(self, conf: DnsConf) -> Addr4:
        return read_auth(self._auth, conf, Deadline(self._monotonic))

    def put(self, conf: DnsConf, ip: Addr4) -> None:
        self._put(conf, ip, Deadline(self._monotonic))

    def _put(self, conf: DnsConf, ip: Addr4, deadline: Deadline) -> None:
        target = ipv4(ip)
        name = conf.name.strip(".").lower()
        if not name.endswith(SUFFIX):
            raise DnsApiError("no_zone")                  # запроса не было: имя не у DuckDNS
        need_token(conf)
        calls = Calls(self._http, conf, deadline)
        code, text = calls.request("GET", f"{URL}?domains={name[:-len(SUFFIX)]}&token={conf.token}&ip={target}")
        answer = text.strip()
        if code == 200 and answer == "OK":
            return
        # «KO» (токен или имя не приняты) и 4xx — явный отказ; 5xx и 408 — исход не известен; прочее — не разобрано
        if (code == 200 and answer == "KO") or refusal_status(code):
            raise calls.fail("refused", answer[:40] or code)
        raise calls.fail("server_error" if code >= 500 or code == 408 else "garbled", answer[:40] or code)

    def check(self, conf: DnsConf) -> Addr4:
        """Чтение у авторитетного сервера и запись того же значения — один вызов с одним сроком."""
        deadline = Deadline(self._monotonic)
        cur = read_auth(self._auth, conf, deadline)
        self._put(conf, cur, deadline)
        return cur


__all__ = ["APPLY_S", "DuckDns", "SUFFIX", "URL"]
