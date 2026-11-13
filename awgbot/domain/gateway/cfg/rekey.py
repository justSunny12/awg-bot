"""rekey.py — смена ключей линка на шлюзе: приглашение, отказ, переключение, отсчёт, фиксация по ответу сервера, поиск рабочего конфига.

Тела — у модуля документа агента шлюза (`agent/gw/cfg/_rekey.py`,
`_rksearch.py`); здесь прежние имена методов, чисел и замка и то, что смотрит
на хост для портов модуля: файл состояния перехода `/etc/awg-gw/link.txn` и
файлы конфигов перехода (экраны держат их в памяти подклассом, тесты
подменяют путь).
"""
from __future__ import annotations

import json
import os

from awgbot.agent.gw.cfg._rekey import AUTO, RK_LOCK as _RK_LOCK  # noqa: F401 — прежние имена
from awgbot.agent.gw.cfg._rksearch import (DEAD_CONFIRM_SECONDS, DECLINED_KEEP, SEARCH_FIRST,  # noqa: F401
                                           SEARCH_MAX_INTERVAL, SEARCH_SECONDS, SWITCH_SECONDS, TICK_SEARCH,
                                           TICK_SWITCHED)
from awgbot.domain.gateway.agentmods import gw
from awgbot.util import jsonfile


class CfgRekeyMixin:
    """Переход ключей — два генерала: решает сервер, а шлюз держит оба конфига
    и ищет рабочий. Состояния (`/etc/awg-gw/link.txn`, переживает перезапуск):
    asked, declined, ready, switched, back."""

    # ── файлы ────────────────────────────────────────────────────────────────

    @staticmethod
    def _rk_path(name: str) -> str:
        from awgbot.infra import gwguard
        return f"{gwguard.GW_ETC}/{name}"

    def rekey_state(self) -> dict:
        return jsonfile.read_dict(self._rk_path("link.txn"))

    def _rk_drop_files(self) -> None:
        for name in ("rekey.next", "rekey.prev"):
            try:
                os.unlink(self._rk_path(name))
            except OSError:
                pass

    def _rk_save(self, st: dict) -> None:
        """Пустое состояние — всё прочь; иначе — запись (файлы конфигов не трогаются)."""
        if not st:
            self._rk_drop_files()
            try:
                os.unlink(self._rk_path("link.txn"))
            except OSError:
                pass
            return
        self._cfg_write_private(self._rk_path("link.txn"), json.dumps(st, ensure_ascii=False))

    # ── приглашение ──────────────────────────────────────────────────────────

    def rekey_next_in(self, msg: dict) -> dict:
        """link_next с сервера. Возвращает {"reply": тело link_ack, "ask": bool,
        "replaced": сообщение прежнего приглашения или None}."""
        return gw(self).cfg.rekey.next_in(msg)

    def rekey_question(self) -> dict | None:
        return gw(self).cfg.rekey.question()

    def rekey_mark_msg(self, chat_id: int, message_id: int) -> None:
        """Приглашение показано этим сообщением — итог и отзыв поправят его."""
        gw(self).cfg.rekey.mark_msg(chat_id, message_id)

    def shown_msg(self, section: str, tag: str = "") -> list | None:
        """Сообщение чата, которым бот шлюза показал вопрос раздела (`link` — приглашение с
        отпечатком `tag`, `keep` — копия настроек): [чат, сообщение, текст], отметка снимается.
        Номер сообщения — состояние интерфейса: его помнит хранилище бота (шов `uiport`); бота в
        процессе нет (шлюз без бота) или отметки нет — None."""
        from awgbot.common import uiport
        try:
            store = uiport.store_at(self.db.path)
        except LookupError:
            return None
        got = store.question_msg_take(section, tag)
        return None if got is None else [got[0], got[1], got[2]]

    def rekey_answer(self, accept: bool) -> dict | None:
        """Ответ человека: «Применить» — ready, «Отмена» — метка отказа. Тело link_ack или None."""
        return gw(self).cfg.rekey.answer(accept)

    def rekey_cancel(self, msg: dict) -> dict | None:
        """link_cancel: сервер отозвал. Было что снимать — {"msg": …}, иначе None."""
        return gw(self).cfg.rekey.cancel(msg)

    # ── переключение ─────────────────────────────────────────────────────────

    def rekey_go(self, msg: dict) -> dict:
        """link_go: переключиться на новые ключи. {"ok", "error", "msg"}."""
        return gw(self).cfg.rekey.go(msg)

    def _rk_apply_file(self, name: str) -> bool:
        return gw(self).cfg.rekey.apply_file(name)

    def _rk_link_apply(self, path: str) -> tuple[bool, str]:
        """--link-apply конфига перехода (в сопряжении — окружение проверки из самого конфига)."""
        return gw(self).cfg.rekey.link_apply(path)

    # ── ответ сервера ────────────────────────────────────────────────────────

    def rekey_server_answered(self) -> dict:
        """Первый подписанный ответ сервера в новой сессии: выбор закреплён.
        {"done": тело link_done или None, "say": итог человеку или "", "msg": …}."""
        return gw(self).cfg.rekey.server_answered()

    # ── отсчёт и поиск ───────────────────────────────────────────────────────

    def rekey_tick(self) -> dict:
        """Такт: сроки и поиск. Замок занят — такт пропускается, не ждёт."""
        return gw(self).cfg.rekey.tick()

    def rekey_tick_every(self) -> int:
        """Сколько секунд до следующего такта перехода; 0 — переход не идёт."""
        return gw(self).cfg.rekey.tick_every()

    def rekey_pending_section(self) -> list[str]:
        """«link» в очереди вопросов, пока приглашение ждёт человека."""
        return gw(self).cfg.rekey.pending_section()
