"""transit.py — VPN-транзит: обвязка локальной сети, свои домены, фиды по каналу.

Тела — у модуля VPN-транзита шлюза агента (`agent/gw/lan/`), рестарт юнита
обвязки — у модуля хоста (`agent/gw/host/_reassert.py`); здесь прежние имена
методов, строки отказов (те же объекты) и ключи состояния (литералами — их
видит сторож реестра владения).
"""

from __future__ import annotations

from awgbot.agent.gw.host import _reassert
from awgbot.agent.gw.lan import _feeds
from awgbot.domain.gateway.agentports_host import module


class TransitMixin:
    """VPN-транзит: обвязка локальной сети, свои домены, фиды по каналу."""
    _LAN_LAST_KEY = "gw_lan_counters"       # {"lan": pkts, "dns": pkts, "lan_at": iso, "dns_at": iso}
    _LAN_FAILS_KEY = "gw_lan_lists_fails"
    _LAN_CHANNEL_HASH_KEY = "gwlink_lists_hash"
    _LAN_CHANNEL_AT_KEY = "gwlink_lists_at"
    _LAN_CHANNEL_CONFIRMED_KEY = "gwlink_lists_confirmed"
    _LAN_FEED_MAX = _feeds._LAN_FEED_MAX

    BUSY_APPLYING = _reassert.BUSY_APPLYING
    BUSY_ACTIVATING = _reassert.BUSY_ACTIVATING
    STILL_APPLYING = _reassert.STILL_APPLYING

    # ── рестарт юнита обвязки ────────────────────────────────────────────────

    def reassert_guarded(self, why: str) -> tuple[bool, str]:
        """Единственный путь к рестарту юнита обвязки — для тика, кнопки
        «Восстановить», путей SSH и перехода имён обвязки: под замком
        применения без ожидания, отказ словами."""
        return module(self, "host").reassert_guarded(why)

    def _reassert_due(self) -> bool:
        """Прошло ли окно троттлинга с последнего реассерта."""
        return module(self, "host").reassert_due()

    def _reassert_throttled(self, why: str) -> bool:
        """Рестарт юнита обвязки не чаще раза в 10 минут."""
        return module(self, "host").reassert_throttled(why)

    # ── локальная сеть без VPN ───────────────────────────────────────────────

    def _upstream_verdict(self) -> bool | None:
        """Отвечает ли апстрим — по статистике dnsmasq, без запроса наружу."""
        return module(self, "lan").upstream_verdict()

    def lan_status(self) -> tuple[dict, list]:
        """(блок для панели, проверки) — только при LAN_MODE=1 в юните; иначе ({}, [])."""
        return module(self, "lan").lan_status()

    def lan_domains(self, cmd: str, domains: list[str]) -> tuple[bool, str]:
        """Свои списки из чата: add | ru | del."""
        return module(self, "lan").lan_domains(cmd, domains)

    def lan_own_counts_refresh(self) -> None:
        """Обновить в снимке последнего тика счётчики своих списков."""
        module(self, "lan").lan_own_counts_refresh()

    def lan_own_lists(self) -> list[tuple[str, str]]:
        """[(vpn|ru, домен)] из скрипта списков."""
        return module(self, "lan").lan_own_lists()

    def lan_lists_now(self) -> tuple[bool, str]:
        """Обновить списки (кнопка и задача): (ok, хвост вывода)."""
        return module(self, "lan").lan_lists_now()

    def lan_router_params(self) -> tuple[str, str]:
        """(подсеть, адрес шлюза) для рецепта роутера."""
        return module(self, "lan").lan_router_params()

    # ── фиды локальной сети по каналу ────────────────────────────────────────

    def _lists_seen_at(self, written: str) -> str:
        """Дата для «📋 Списки · обн. …»: позднее из записи списков и подтверждения сервера."""
        return module(self, "lan").lists_seen_at(written)

    def lan_feeds_applied_hash(self) -> str:
        """Отпечаток фидов, применённых из канала; пусто — не применяли."""
        return module(self, "lan").lan_feeds_applied_hash()

    def lan_feeds_from_channel_fresh(self) -> bool:
        """Фиды возит канал — своя задача никуда не ходит."""
        return module(self, "lan").lan_feeds_from_channel_fresh()

    def lan_feeds_touch(self, digest: str = "") -> None:
        """Отметка «канал подтвердил фиды»."""
        module(self, "lan").lan_feeds_touch(digest)

    def apply_lan_feeds(self, digest: str, packed_b64: str) -> dict:
        """Применить фиды, привезённые каналом: {ok, error}."""
        return module(self, "lan").apply_lan_feeds(digest, packed_b64)

    def lan_lists_update(self) -> list:
        """Задача планировщика: обновить списки; два провала подряд — замечание."""
        return module(self, "lan").lan_lists_update()
