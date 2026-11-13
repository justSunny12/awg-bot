"""keep.py — копия настроек шлюза для резервной копии сервера AWG, сторона агента:
сбор (domain/gwkeep), чистота установки, применение блока с сервера, вопрос
человеку и ответ.

Тела — у модуля копии настроек агента шлюза (`agent/gw/keep/`), порты —
`agentports_keep.py`; здесь прежние имена методов и ключей.
"""
from __future__ import annotations

from awgbot.agent.gw.keep import _send
from awgbot.agent.gw.keep._apply import KINDS  # noqa: F401 — прежнее имя
from awgbot.agent.gw.keep._send import TRAFFIC_EVERY_S  # noqa: F401 — прежнее имя
from awgbot.domain.gateway.agentmods import gw


class KeepMixin:
    _KEEP_BASE_KEY = _send.GW_KEEP_BASE_KEY
    _KEEP_SYNCED_KEY = _send.GW_KEEP_SYNCED_KEY
    _KEEP_ACKED_KEY = _send.GW_KEEP_ACKED_KEY
    _KEEP_ASK_KEY = _send.GW_KEEP_ASK_KEY
    _KEEP_ANSWERED_KEY = _send.GW_KEEP_ANSWERED_KEY
    _KEEP_TRAFFIC_KEY = _send.GW_KEEP_TRAFFIC_KEY
    _KEEP_TRAFFIC_GOT_KEY = _send.GW_KEEP_TRAFFIC_GOT_KEY
    _KEEP_FW_PENDING_KEY = _send.GW_KEEP_FW_PENDING_KEY
    _KEEP_MSG_KEY = _send.GW_KEEP_MSG_KEY

    # ── сбор ─────────────────────────────────────────────────────────────────

    def keep_collect(self) -> dict:
        """Что знает только шлюз — закрытым списком."""
        return gw(self).keep.collect()

    def keep_print(self) -> str:
        return gw(self).keep.print_()

    def keep_base_note(self) -> None:
        """Первая установка: запомнить настройки по умолчанию."""
        gw(self).keep.base_note()

    def keep_new(self) -> bool:
        """Новая установка, ни разу не синхронизированная с сервером."""
        return gw(self).keep.new()

    def keep_fresh(self) -> bool:
        """Новая установка, в которой человек ничего из списка не правил."""
        return gw(self).keep.fresh()

    def keep_hello(self) -> dict:
        return gw(self).keep.hello()

    # ── отправка ─────────────────────────────────────────────────────────────

    def keep_block(self) -> dict:
        return gw(self).keep.block()

    def keep_due(self) -> bool:
        """Блок пора отправить: настройки разошлись с подтверждёнными, или
        счёт линка вырос и прошло ~6 часов."""
        return gw(self).keep.due()

    def keep_sent(self, block: dict) -> None:
        gw(self).keep.sent(block)

    def keep_acked(self, digest: str) -> None:
        """keep_ok: сервер подтвердил отпечаток — установка синхронизирована."""
        gw(self).keep.acked(digest)

    def keep_ask_drop(self) -> bool:
        """keep_ok / keep_none: висящий вопрос снимается. True — вопрос был."""
        return gw(self).keep.ask_drop()

    def keep_mark_msg(self, chat_id: int, message_id: int, text: str = "") -> None:
        """Вопрос показан этим сообщением (text — его текст)."""
        gw(self).keep.mark_msg(chat_id, message_id, text)

    def keep_msg_pop(self) -> list | None:
        """[chat, message, text] сообщения с вопросом; нет — None."""
        return gw(self).keep.msg_pop()

    # ── блок с сервера ───────────────────────────────────────────────────────

    def keep_traffic_apply(self, traffic) -> bool:
        """Счёт линка того же месяца продолжает цифры блока — один раз."""
        return gw(self).keep.traffic_apply(traffic)

    def keep_apply(self, items) -> dict:
        """Применить блок: conf, firewall.env без SSH_PORT и реассерт, своя почта
        с памяткой; сбой посреди — записанное откатывается. {"ok", "error", "groups"}."""
        return gw(self).keep.apply(items)

    def keep_fw_finish(self, *, throttled: bool = True) -> bool:
        """Файервол с сервера записан, а юнит обвязки не перезапущен: перезапуск —
        сразу после записи, иначе тактом монитора. True — перезапущен."""
        return gw(self).keep.fw_finish(throttled=throttled)

    def keep_back_in(self, body: dict) -> dict:
        """keep_back с сервера. {"action": "send" | "ask" | "wait"}; итог применения — событием модуля."""
        return gw(self).keep.back_in(body)

    # ── вопрос и ответ ───────────────────────────────────────────────────────

    def keep_section(self) -> str:
        """Раздел очереди вопросов: keep / keep_dev / keep_same; вопроса нет — пусто."""
        return gw(self).keep.section()

    def keep_question(self) -> dict | None:
        return gw(self).keep.question()

    def keep_answer(self, accept: bool) -> dict:
        """«Вернуть / перенести» — применить блок; «оставить» — своё остаётся.
        {"ok", "accepted", "why", "from", "at", "error"}."""
        return gw(self).keep.answer(accept)
