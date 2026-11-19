"""net.py — настоящие швы сети тела записи: запросы HTTPS провайдерам (`api.Http`) и системный резолвер
(`api.Resolve`). Их создаёт сборка модуля; тесты подставляют свои.

Только IPv4 (`common/net4`: соединение не дольше срока запроса, неудача соединения — второй проход по адресам);
системный резолвер — с его кэшем, как у пользователей, разрешение — в своём потоке с потолком ожидания
(`common.dnsauth.SystemNet.lookup`: своего срока у `getaddrinfo` нет).
"""
from __future__ import annotations

import base64
import ipaddress
import urllib.error
import urllib.request
from typing import Final, Mapping

from awgbot.agent.reserve.record.model import DnsApiError
from awgbot.common import net4
from awgbot.common.dnsauth import SystemNet

DETAIL_MAX: Final = 200


class NetHttp:
    """Один запрос: (код HTTP, тело). Ответа HTTP нет (сеть, TLS, срок) — `DnsApiError("silent")` с текстом системы
    (без адреса запроса: в нём бывает токен)."""

    def request(self, method: str, url: str, *, headers: Mapping[str, str], body: bytes | None, timeout: float,
                auth: tuple[str, str] | None = None) -> tuple[int, str]:
        hdrs = dict(headers)
        if auth is not None:
            hdrs["Authorization"] = "Basic " + base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            with net4.urlopen(req, timeout=min(float(timeout), net4.TIMEOUT_S)) as resp:   # наружу — не дольше 10 с
                return int(resp.status), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return int(e.code), e.read().decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001 — DNS, TLS, срок, обрыв: ответа HTTP нет
            raise DnsApiError("silent", (str(getattr(e, "reason", "")) or e.__class__.__name__)[:DETAIL_MAX]) from None


class SystemResolve:
    """Адреса IPv4 имени у системного резолвера не дольше `timeout`; не разрешилось — пусто. Адрес IPv4 вместо имени —
    он сам."""

    def __init__(self, net: SystemNet | None = None) -> None:
        self._net: Final = net if net is not None else SystemNet()

    def __call__(self, host: str, timeout: float) -> list[str]:
        try:
            return [str(ipaddress.IPv4Address(host.strip()))]
        except ValueError:
            pass
        return self._net.lookup(host, timeout)


__all__ = ["NetHttp", "SystemResolve"]
