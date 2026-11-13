"""uplink.py — конфиг аплинка с сервера AWG: сравнение со стоящим, ключи признания, наблюдение «аплинк мёртв», решение, ожидающий конфиг файлом.

Тела — у модуля документа агента шлюза (`agent/gw/cfg/_uplink.py`); здесь
прежние имена методов и чисел и то, что смотрит на хост для портов модуля:
интерфейс и текст аплинка (такт монитора кладёт интерфейс в `_uplink_state`
этого объекта), ключи признания из юнита, ожидающий конфиг файлом.
"""
from __future__ import annotations

import os

from awgbot.agent.gw.cfg._uplink import _POLICY_KEYS, UPLINK_ALIVE_SECONDS, UPLINK_DEAD_SECONDS  # noqa: F401
from awgbot.domain.gateway.agentmods import gw

from .. import base


class CfgUplinkMixin:
    """Аплинк — единственная дорога агента в Telegram: новый конфиг — только с
    согласия человека в чате; молча — ключи признания и аварийно. Транзакция — uplinktxn."""

    # ── что стоит ────────────────────────────────────────────────────────────

    def cfg_uplink_if(self, cached: bool = False) -> str:
        """Интерфейс аплинка. cached — без единого вызова команд (для снимка):
        то, что тик уже определил, или решение скрипта из файла статуса."""
        from awgbot.common import config
        from awgbot.infra import gwguard
        if not cached:
            return gwguard.uplink_interface()
        state = self.__dict__.get("_uplink_state")
        if state and state[0]:
            return state[0]
        return config.GW_UPLINK_IF or gwguard.script_status().get("UPLINK_IF", "").strip()

    def cfg_uplink_text(self, cached: bool = False) -> str:
        from awgbot.infra import gwguard
        iface = self.cfg_uplink_if(cached)
        if not iface:
            return ""
        try:
            return base.pathlib_read(gwguard.uplink_conf_path(iface))
        except OSError:
            return ""

    @staticmethod
    def cfg_uplink_keys() -> tuple[str, str]:
        """Ключи признания из юнита обвязки: (GATEWAY_PUBKEY, GATEWAY_PREV_PUBKEY)."""
        from awgbot.infra import gwguard
        return gwguard.unit_env("GATEWAY_PUBKEY"), gwguard.unit_env("GATEWAY_PREV_PUBKEY")

    def cfg_uplink_print(self, cached: bool = False) -> str:
        """Отпечаток стоящего аплинка: конфиг без строк политики и ключи
        признания из юнита. Аплинка нет — пусто. cached — для снимка, без команд."""
        return gw(self).cfg.uplink.print_(cached)

    # ── ожидающий конфиг — файлом, не в базе ─────────────────────────────────
    # Пока приглашение висит, конфиг с приватным ключом устройства лежит в
    # /etc/awg-gw/uplink.pending (0600 root), в базе — только ключи признания.

    @staticmethod
    def _cfg_uplink_pending_path() -> str:
        from awgbot.infra import gwguard
        return f"{gwguard.GW_ETC}/uplink.pending"

    def _cfg_uplink_pending_put(self, value: dict) -> dict:
        """Конфиг — в файл; возвращает значение для базы (без конфига)."""
        self._cfg_write_private(self._cfg_uplink_pending_path(), str(value.get("conf") or ""))
        return {k: v for k, v in value.items() if k != "conf"}

    def _cfg_uplink_pending_fill(self, value: dict) -> dict:
        """Значение из базы + конфиг из файла (нет файла — пустой конфиг)."""
        if "conf" in value:
            return value
        try:
            conf = base.pathlib_read(self._cfg_uplink_pending_path())
        except OSError:
            conf = ""
        return {**value, "conf": conf}

    def _cfg_uplink_pending_drop(self) -> None:
        try:
            os.unlink(self._cfg_uplink_pending_path())
        except OSError:
            pass
