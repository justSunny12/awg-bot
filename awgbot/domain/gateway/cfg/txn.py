"""txn.py — транзакция env + link: юнит обвязки и конфиг линка одним шагом, проба, откат.

Тела — у модуля документа агента шлюза (`agent/gw/cfg/_txn.py`); здесь прежние
имена методов и чисел и то, что смотрит на хост для портов модуля: пути файлов
транзакции, запись закрытого файла, подсети интерфейса шлюза.
"""
from __future__ import annotations

import os

from awgbot.agent.gw.cfg._txn import FRESH_SECONDS, PROBE_SECONDS  # noqa: F401 — прежние имена
from awgbot.domain.gateway.agentmods import gw


class CfgTxnMixin:
    """env и link — одна транзакция: юнит, конфиг линка, реассерт, проба; отказ
    на любом шаге — юнит прежним текстом, прежний конфиг линка, реассерт."""

    def cfg_link_next_path(self) -> str:
        from awgbot.infra import gwguard
        return f"{gwguard.GW_ETC}/link.next"

    def cfg_link_prev_path(self) -> str:
        from awgbot.infra import gwguard
        return f"{gwguard.GW_ETC}/link.prev"

    @staticmethod
    def _cfg_write_private(path: str, text: str) -> None:
        from awgbot.util.fsatomic import write_private
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        write_private(path, text)

    def _cfg_iface_nets(self) -> list[str]:
        """Подсети интерфейса шлюза по умолчанию — с ними AllowedIPs линка
        пересекаться не вправе; тот же список уходит второму рубежу (скрипту)."""
        from awgbot.infra import gwguard
        try:
            return list(gwguard.lan_nets())
        except Exception:                                  # noqa: BLE001 — нет ip, нет интерфейса: правило без этой части
            return []

    def cfg_env_changes(self, env: dict) -> dict:
        """Какие строки юнита отличаются от желаемых."""
        return gw(self).cfg.env_changes(env)

    def cfg_link_changed(self, link_text: str) -> bool:
        return gw(self).cfg.link_changed(link_text)

    def cfg_apply_env_link(self, env: dict, link_text: str | None) -> dict:
        """Применить проверенные env и (если прислан) конфиг линка одной
        транзакцией. Возвращает {"ok", "changed": [ключи документа и "link"],
        "error", "retry", "how"} — how: unchanged | syncconf | restarted."""
        return gw(self).cfg.apply_env_link(env, link_text)
