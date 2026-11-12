"""bundle.py — операции с кнопки, метка выпуска файла конфигурации, токен пометки.

Тела — у модуля хоста шлюза агента (`agent/gw/host/`); здесь прежние имена
методов и ключ метки выпуска (литералом — его видит сторож реестра владения).
"""

from __future__ import annotations

from awgbot.domain.gateway.agentports_host import module


class BundleMixin:
    """Операции с кнопки, метка выпуска, токен пометки."""

    _BUNDLE_ISSUED_KEY = "gw_bundle_issued_at"

    def restart_link(self) -> tuple[bool, str]:
        """Мягкий рестарт линка: down/up интерфейса без пересборки обвязки."""
        return module(self, "host").restart_link()

    def restart_awg(self) -> tuple[bool, str]:
        """То же, что restart_link, — общее имя для раздела «🔧 Сервис» обеих ролей."""
        return module(self, "host").restart_awg()

    def reassert(self) -> tuple[bool, str]:
        """Полный реассерт под общим замком применения."""
        return module(self, "host").reassert()

    def bundle_issued_applied(self) -> int:
        """Метка выпуска применённого — старшая из базы агента и файла обвязки."""
        return module(self, "host").bundle_issued_applied()

    def bundle_issued_raise(self, ts: int) -> None:
        """Применённое — не старее ts (двигается после смены ключей линка)."""
        module(self, "host").bundle_issued_raise(ts)

    def _unit_settled(self, limit: float) -> str:
        """Подождать выхода юнита обвязки из activating; итоговое ActiveState."""
        return module(self, "host").unit_settled(limit)

    def gateway_claim_if_needed(self) -> str | None:
        """Токен пометки для канала, если шлюз в основном боте не помечен; иначе None."""
        return module(self, "host").gateway_claim_if_needed()

    def gateway_claim_message(self, pubkey: str) -> str:
        """Подписанный ключом линка токен «я шлюз с таким аплинком»."""
        return module(self, "host").gateway_claim_message(pubkey)

    def gateway_mark_status(self) -> str:
        """Помечен ли шлюз: решение скрипта обвязки при последнем прогоне; иначе «?»."""
        return module(self, "host").gateway_mark_status()
