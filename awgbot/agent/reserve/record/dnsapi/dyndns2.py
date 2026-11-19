"""dyndns2.py — протокол DynDNS2: No-IP, Dynu, OVH DynHost, deSEC и подобные.

`GET https://<сервер>/nic/update?hostname=<имя>&myip=<ip>` с basic auth (логин — `DnsConf.user`, пароль —
`DnsConf.token`, сервер — `DnsConf.server`: схема и хост с портом). API чтения у протокола нет — нынешнее значение
читается у авторитетного сервера зоны. Ответы `good`/`nochg` — успех, остальное — отказ с кодом протокола.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.reserve.record.api import Http
from awgbot.agent.reserve.record.dnsapi.common import (AuthRead, Calls, Deadline, ipv4, need_token, read_auth,
                                                         refusal_status)
from awgbot.agent.reserve.record.model import DnsApiError, DnsConf
from awgbot.agent.reserve.res.model import Provider
from awgbot.proto.types import Addr4

PATH: Final = "/nic/update"
# срок доставки правки на авторитетные серверы: цифр у провайдеров протокола не найдено — общий предел
APPLY_S: Final = 300
# ответы протокола «правка не принята» (учётная запись, имя, блокировка) — исход известен
REFUSE_WORDS: Final = frozenset({"badauth", "nohost", "abuse", "notfqdn", "badagent", "!donator", "numhost"})
# ответы «сбой у провайдера» — исход не известен
FAULT_WORDS: Final = frozenset({"911", "dnserr"})


def url(conf: DnsConf) -> str:
    """Адрес обновления: сервер без схемы — https; путь протокола дописывается (сервер, записанный с путём, — без
    второго пути)."""
    server = conf.server.strip().strip("/")
    if not server:
        raise DnsApiError("no_server")                    # запроса не было
    if "://" not in server:
        server = "https://" + server
    if server.endswith(PATH):
        server = server[:-len(PATH)]
    return server + PATH


class DynDns2:
    id: Provider = "dyndns2"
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
        where = url(conf)
        need_token(conf)
        calls = Calls(self._http, conf, deadline)
        code, text = calls.request("GET", f"{where}?hostname={conf.name}&myip={target}", auth=(conf.user, conf.token))
        answer = text.strip()
        word = answer.split()[0] if answer else ""
        if code == 200 and word in ("good", "nochg"):
            return
        # коды отказа протокола и 4xx — правка не принята; 911, dnserr, 5xx, 408 — исход не известен
        if (code == 200 and word in REFUSE_WORDS) or refusal_status(code):
            raise calls.fail("refused", answer[:40] or code)
        if word in FAULT_WORDS or code >= 500 or code == 408:
            raise calls.fail("server_error", answer[:40] or code)
        raise calls.fail("garbled", answer[:40] or code)

    def check(self, conf: DnsConf) -> Addr4:
        """Чтение у авторитетного сервера и запись того же значения — один вызов с одним сроком."""
        deadline = Deadline(self._monotonic)
        cur = read_auth(self._auth, conf, deadline)
        self._put(conf, cur, deadline)
        return cur


__all__ = ["APPLY_S", "DynDns2", "FAULT_WORDS", "PATH", "REFUSE_WORDS", "url"]
