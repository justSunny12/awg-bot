"""record.py — факт записи DNS у авторитетного сервера зоны: опора пересылки, не зависящая от слова резерва.

Сменить запись резерв может только конвертом DNS под главным ключом, то есть после открытия по точкам ключа кворума
или по коду. Кэш на `RECORD_CACHE_S` ± 40 %: пересылку решает каждый такт, а запрос к авторитетным серверам — сеть, и
ровный маячок со шлюза ни к чему. Не прочиталось и кэша нет — `None` («не знаю»): пересылка тогда не меняется.
"""
from __future__ import annotations

import threading
from typing import Callable, Final, Protocol, Sequence

from awgbot.agent.gw.reserve.model import RECORD_CACHE_S
from awgbot.common import dnsauth


class Authority(Protocol):
    """Чтение записи у авторитетного сервера зоны мимо кэшей (`common/dnsauth`), сроки ≤ 10 с."""

    def addrs(self, name: str) -> Sequence[str]:
        """Адреса A записи `name`. Не прочиталась — `OSError` (или `ValueError` — ответ не разобран)."""
        ...


class AuthDns:
    """`Authority` по умолчанию — общий помощник `common/dnsauth` (поход к серверам имён зоны со сроком
    `dnsauth.BUDGET_S`); отказ кодом — `OSError` с кодом (для журнала)."""

    def __init__(self, names: dnsauth.Names) -> None:
        self._names: Final = names

    def addrs(self, name: str) -> Sequence[str]:
        got = self._names.authoritative(name)
        if got is None:
            fault = self._names.fault
            raise OSError(f"dnsauth: {fault.code if fault is not None else 'silent'}")
        return got[0]


class Record:
    def __init__(self, dns: Authority, *, monotonic: Callable[[], float], jitter: Callable[[float], float]) -> None:
        self._dns: Final = dns
        self._mono: Final = monotonic
        self._jitter: Final = jitter
        self._lock: Final = threading.Lock()
        self._cache: dict[str, tuple[float, bool, float]] = {}      # имя|адрес → (когда, ответ, срок)

    def points_to(self, name: str, ip: str) -> bool | None:
        """Запись `name` у авторитетного сервера содержит `ip`; не прочиталась — прежний ответ, без него — `None`."""
        now = self._mono()
        key = f"{name}|{ip}"
        with self._lock:
            hit = self._cache.get(key)
        if hit is not None and now - hit[0] < hit[2]:
            return hit[1]
        try:
            ok = ip in tuple(self._dns.addrs(name))
        except (OSError, ValueError):
            return hit[1] if hit is not None else None
        with self._lock:
            self._cache[key] = (now, ok, self._jitter(RECORD_CACHE_S))
        return ok


__all__ = ["AuthDns", "Authority", "Record"]
