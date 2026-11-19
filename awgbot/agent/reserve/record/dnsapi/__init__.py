"""dnsapi — провайдеры A-записи имени пользователей: чтение, смена и проверка настройки у провайдера.

Запись — арбитр VPN: куда она указывает, туда идут пользователи. Факт смены — не ответ API, а чтение у
авторитетного сервера зоны (`common.dnsauth`); провайдер без API чтения (DuckDNS, DynDNS2, «вручную») и сам читает
там. Провайдеры: Cloudflare, DigitalPlat, DuckDNS, протокол DynDNS2 (No-IP, Dynu, OVH DynHost, deSEC и подобные) и
«вручную» (запись меняет человек: правка — `not_supported`). Только IPv4.

Отказ — `DnsApiError`: явный отказ (`known`: правка не принята, исход известен) против «исход не известен» (сеть,
5xx, ответ не разобран — провайдер мог правку принять, факт читается у авторитетного сервера до срока `apply_s`).
"""
from __future__ import annotations

from typing import Callable, Final, Mapping

from awgbot.agent.reserve.record.api import DnsProvider, Http
from awgbot.agent.reserve.record.dnsapi.cloudflare import Cloudflare
from awgbot.agent.reserve.record.dnsapi.common import AuthRead
from awgbot.agent.reserve.record.dnsapi.digitalplat import DigitalPlat
from awgbot.agent.reserve.record.dnsapi.duckdns import DuckDns
from awgbot.agent.reserve.record.dnsapi.dyndns2 import DynDns2
from awgbot.agent.reserve.record.dnsapi.manual import Manual
from awgbot.agent.reserve.record.model import APPLY_DEFAULT_S, DnsApiError

Kind = Callable[[Http, AuthRead, Callable[[], float]], DnsProvider]
_KINDS: Final[Mapping[str, Kind]] = {"cloudflare": Cloudflare, "digitalplat": DigitalPlat, "duckdns": DuckDns,
                                     "dyndns2": DynDns2, "manual": Manual}
_APPLY: Final[Mapping[str, int]] = {"cloudflare": Cloudflare.apply_s, "digitalplat": DigitalPlat.apply_s,
                                    "duckdns": DuckDns.apply_s, "dyndns2": DynDns2.apply_s, "manual": Manual.apply_s}


def make(provider: str, *, http: Http, auth: AuthRead, monotonic: Callable[[], float]) -> DnsProvider:
    """Провайдер по коду (`res.model.Provider`). `http` — шов запросов HTTPS (`record.api.Http`); `auth` — чтение
    записи у авторитетного сервера (`common.AuthRead`, провайдерам без API чтения); `monotonic` — часы бюджета вызова
    (`PROVIDER_BUDGET_S`). Сети при сборке нет. Код не из перечня — `DnsApiError("unknown_provider")`."""
    kind = _KINDS.get(provider)
    if kind is None:
        raise DnsApiError("unknown_provider", provider[:40])
    return kind(http, auth, monotonic)


def apply_s(provider: str) -> int:
    """Предел доставки правки провайдера из API на авторитетные серверы (`DnsProvider.apply_s`) без сборки
    провайдера; код не из перечня — `APPLY_DEFAULT_S`."""
    return _APPLY.get(provider, APPLY_DEFAULT_S)


__all__ = ["apply_s", "make"]
