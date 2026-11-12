"""session.py — сессия: открыта/закрыта, последний раз на связи, причина обрыва.

Тело — у модуля канала агента (`agent/slots/session/_session.py`); здесь
прежние имена методов и ключей.
"""
from __future__ import annotations

from awgbot.agent.slots.chan.live import GWLINK_FRESH_HANDSHAKE_S  # noqa: F401  — прежнее имя (тесты, карточка)
from awgbot.domain.services.gateway_link import slotkeys

from .common import chan


class SessionMixin:
    _GWLINK_SESSION_KEY = "gwlink_session"
    _GWLINK_SEEN_KEY = "gwlink_seen"
    _GWLINK_SNAP_KEY = "gwlink_snap"
    _GWLINK_SNAP_REV_KEY = "gwlink_snap_rev"
    _GWLINK_SNAP_AT_KEY = "gwlink_snap_at"
    _GWLINK_SNAP_TS_KEY = "gwlink_snap_ts"
    _GWLINK_ERROR_KEY = "gwlink_error"
    _GWLINK_CAPS_KEY = "gwlink_caps"

    def _gwlink_key(self, key: str, slot_id: int) -> str:
        return slotkeys.key(key, slot_id)

    # ── сессия ───────────────────────────────────────────────────────────────

    def gwlink_session_opened(self, slot_id: int, agent: str, proto: int, caps=()) -> None:
        chan(self).session_opened(slot_id, agent, proto, caps)

    def gwlink_seen_touch(self, slot_ids) -> None:
        """«Последний раз на связи» у слотов с открытой сессией и свежим хендшейком линка."""
        chan(self).seen_touch(slot_ids)

    def gwlink_session_closed(self, slot_id: int) -> None:
        chan(self).session_closed(slot_id)

    def gwlink_agent_caps(self, slot_id: int) -> list[str]:
        """Возможности агента слота — из сессии, а без неё из последнего hello."""
        return chan(self).agent_caps(slot_id)

    def gwlink_agent_outdated(self, slot_id: int) -> bool:
        """Агент слота на связь выходил, а документа конфигурации (cfg1) не принимает."""
        return chan(self).agent_outdated(slot_id)

    def gwlink_sessions_reset(self) -> None:
        """Старт процесса: ни одной живой сессии быть не может."""
        chan(self).sessions_reset()

    def gwlink_note_error(self, slot_id: int, reason: str) -> None:
        """Почему сервер оборвал сессию."""
        chan(self).note_error(slot_id, reason)

    def gwlink_session(self, slot_id: int) -> dict:
        """{'since', 'agent', 'proto', 'caps': [...]} или пусто — не на связи."""
        return chan(self).session(slot_id)
