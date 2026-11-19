"""common.py — общее провайдерам записи: вызов с бюджетом, чтение у авторитетного сервера, разбор ответа, отказы
кодами.

Один вызов провайдера (`read`, `put`, `check`) — несколько запросов HTTP (Cloudflare ищет зону, затем запись, затем
правит её): каждый запрос — не дольше `PROVIDER_TIMEOUT_S`, весь вызов — не дольше `PROVIDER_BUDGET_S` по монотонным
часам. Срок вышел до следующего запроса — `DnsApiError("silent")`: провайдер мог принять то, что успело уйти, — исход
не известен. Повтор неудачного соединения — дело шва `Http` (в пределах срока запроса).

Текст системы в отказе — ответ провайдера, обрезанный, без токена, логина и пароля: всё, что из настройки, из текста
вычищается до того, как отказ уходит дальше.
"""
from __future__ import annotations

import ipaddress
import json
from typing import Callable, Final, Mapping, Protocol

from awgbot.agent.reserve.record.api import Http
from awgbot.agent.reserve.record.model import PROVIDER_BUDGET_S, PROVIDER_TIMEOUT_S, ApiFault, DnsApiError, DnsConf
from awgbot.common.dnsauth import DnsFault
from awgbot.proto.types import Addr4

DETAIL_MAX: Final = 200                  # знаков текста системы в отказе
HIDDEN: Final = "***"


class AuthRead(Protocol):
    """Запись A у авторитетного сервера зоны (общий помощник `common.dnsauth`): адреса по возрастанию и наименьший
    TTL (пусто и 0 — записи нет); не прочитано — `dnsauth.DnsFault`."""

    def __call__(self, name: str) -> tuple[tuple[str, ...], int]: ...


def refusal_status(code: int) -> bool:
    """Код HTTP явного отказа: 4xx, кроме 408 (таймаут запроса — исход не известен)."""
    return 400 <= int(code) < 500 and int(code) != 408


def scrub(text: str, conf: DnsConf) -> str:
    """Текст системы без секретов настройки, обрезанный."""
    out = str(text)
    for secret in (conf.token, conf.user):
        if secret:
            out = out.replace(secret, HIDDEN)
    return out.strip()[:DETAIL_MAX]


def ipv4(text: object) -> Addr4:
    """Строка — адрес IPv4, иначе `DnsApiError("not_ipv4")`."""
    try:
        return Addr4(str(ipaddress.IPv4Address(str(text or "").strip())))
    except ValueError:
        raise DnsApiError("not_ipv4", str(text)[:40]) from None


def need_token(conf: DnsConf) -> None:
    """Провайдер с API без токена (пароля) — явный отказ до запроса: запрос с пустым токеном отказ и получил бы."""
    if not conf.token:
        raise DnsApiError("token")


class Calls:
    """Запросы одного вызова провайдера в пределах его бюджета. Отказ — `DnsApiError` с вычищенным текстом."""

    def __init__(self, http: Http, conf: DnsConf, monotonic: Callable[[], float]) -> None:
        self._http: Final = http
        self._conf: Final = conf
        self._monotonic: Final = monotonic
        self._until: Final = monotonic() + PROVIDER_BUDGET_S

    def fail(self, fault: ApiFault, detail: object = "") -> DnsApiError:
        return DnsApiError(fault, scrub(str(detail), self._conf))

    def request(self, method: str, url: str, *, headers: Mapping[str, str] | None = None,
                body: Mapping[str, object] | None = None, auth: tuple[str, str] | None = None) -> tuple[int, str]:
        rest = self._until - self._monotonic()
        if rest <= 0:
            raise DnsApiError("silent", "budget")
        hdrs = {"User-Agent": "awg-bot", **(headers or {})}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        try:
            return self._http.request(method, url, headers=hdrs, body=data, timeout=min(PROVIDER_TIMEOUT_S, rest),
                                      auth=auth)
        except DnsApiError as e:
            raise self.fail(e.fault, e.detail) from None

    def json_call(self, method: str, url: str, *, headers: Mapping[str, str] | None = None,
                  body: Mapping[str, object] | None = None, ok: Callable[[int, dict[str, object]], bool],
                  error: Callable[[dict[str, object]], str]) -> dict[str, object]:
        """Запрос к API с ответом-объектом JSON: не JSON и не объект — `garbled` (исход не известен); не `ok` — явный
        отказ при 4xx (кроме 408), иначе `server_error`."""
        code, text = self.request(method, url, headers=headers, body=body)
        try:
            data = json.loads(text)
        except ValueError:
            raise self.fail("garbled", f"{code}") from None
        if not isinstance(data, dict):                    # список, строка, число — не ответ API
            raise self.fail("garbled", f"{code}")
        if not ok(code, data):
            raise self.fail("refused" if refusal_status(code) else "server_error", error(data) or f"{code}")
        return data


def read_auth(auth: AuthRead, conf: DnsConf) -> Addr4:
    """Нынешнее значение записи у авторитетного сервера (провайдер без API чтения): записи нет — `no_record`; не
    прочитано — `silent` с кодом чтения в тексте системы."""
    try:
        addrs, _ttl = auth(conf.name)
    except DnsFault as e:
        raise DnsApiError("silent", e.code) from None
    if not addrs:
        raise DnsApiError("no_record")
    return ipv4(addrs[0])


__all__ = ["AuthRead", "Calls", "DETAIL_MAX", "HIDDEN", "ipv4", "need_token", "read_auth", "refusal_status", "scrub"]
