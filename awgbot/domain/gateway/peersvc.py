"""peersvc.py — сервисы соседних сетей.

Тела — у модуля сервисов соседних сетей шлюза агента (`agent/gw/svc/`);
здесь прежние имена методов и ключи состояния (литералами — их видит сторож
реестра владения).
"""

from __future__ import annotations

from awgbot.domain.gateway.agentports_host import module


class PeerServicesMixin:
    """Сервисы соседних сетей."""
    _SVC_LOCAL_KEY = "gw_svc_local"          # свой список после обзора, JSON
    _SVC_PEER_KEY = "gw_peer_svc"            # применённый чужой: {"hash", "items"}
    _SVC_PEER_ERR_KEY = "gw_peer_svc_err"    # последняя ошибка применения
    _SVC_NUDGE_KEY = "gw_peer_svc_nudge"     # как _OWN_NUDGE_KEY, для записей SMB
    _SVC_PENDING_KEY = "gw_peer_svc_pending" # не применённое из-за обвязки: {"hash","items"} — повтор

    def services_active(self) -> bool:
        return module(self, "svc").services_active()

    def services_local(self) -> list[dict]:
        """SMB-серверы этой сети, найденные обзором (после чистки)."""
        return module(self, "svc").services_local()

    def services_scan(self) -> bool:
        """Обзор mDNS своей сети. True — свой список изменился, пора слать серверу."""
        return module(self, "svc").services_scan()

    def services_peer(self) -> dict:
        return module(self, "svc").services_peer()

    def services_applied_hash(self) -> str:
        """Отпечаток применённых записей соседей — в hello канала."""
        return module(self, "svc").services_applied_hash()

    def apply_peer_services(self, digest: str, items) -> dict:
        """Записи соседей от сервера → dnsmasq: {ok, error, n}."""
        return module(self, "svc").apply_peer_services(digest, items)

    def services_retry(self) -> dict | None:
        """Повтор отложенного применения; None — повторять нечего."""
        return module(self, "svc").services_retry()

    def services_status(self) -> tuple[dict, list]:
        """(блок панели, проверки группы «svc»)."""
        return module(self, "svc").services_status()
