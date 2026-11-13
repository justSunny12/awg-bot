"""nav.py — прежние имена базы для следов интерфейса бота: живое меню, история меню и
служебные сообщения (NavMixin), снимки списков и записи сообщений (ListSnapMixin).

Сами следы и их правила — в хранилище бота (awgbot/bot/store, файл рядом с базой):
бот ходит туда сам. Здесь — переход для тех, кто ещё зовёт базу: прежний слой резерва
(право отвечать ушло резерву — записи с кнопками действия прочь; снимок хвоста журнала
пишет `listsnap.snap_param` по базе) и тесты. Своего SQL и своих правил здесь нет. Бота
слой базы не импортирует: хранилище берётся через шов common/uiport (его ставит пакет
хранилища при импорте; в процессе без бота следов интерфейса нет — LookupError).

Пока следы лежали в общей базе, их запись была коммитом базы: подписчики коммита
(сброс горячих ключей, кэша «кто это» и крючок пакета резерва) видели её с тем же видом
транзакции. Это сохранено: база при создании подписывается на коммиты хранилища
своего файла (`bind`), без сильной ссылки на себя.
"""
from __future__ import annotations

import weakref

from awgbot.common import uiport

NAV_HISTORY_CAP = 30                  # то же число у хранилища (bot/store/nav)


def ui(db):
    """Хранилище бота при этой базе."""
    return uiport.store_at(db.path)


def bind(db) -> None:
    """Коммит хранилища бота при базе — для подписчиков базы тот же коммит, что прежде."""
    ref = weakref.ref(db)
    path = uiport.paths_for_base(db.path)[0]

    def relay(kind: str) -> None:
        d = ref()
        if d is None:
            uiport.unlisten(path, relay)
            return
        d._ui_committed(kind)

    uiport.listen(path, relay)


class NavMixin:
    _NAV_HISTORY_CAP = NAV_HISTORY_CAP

    def get_nav_message_id(self, chat_id: int):
        return ui(self).get_nav_message_id(chat_id)

    def nav_touch(self, chat_id: int, message_id: int):
        return ui(self).nav_touch(chat_id, message_id)

    def set_nav_message_id(self, chat_id: int, message_id) -> None:
        ui(self).set_nav_message_id(chat_id, message_id)

    def pop_nav_history(self, chat_id: int) -> list:
        return ui(self).pop_nav_history(chat_id)

    def add_content_msg_id(self, chat_id: int, message_id: int) -> None:
        ui(self).add_content_msg_id(chat_id, message_id)

    def remove_content_msg_id(self, chat_id: int, message_id: int) -> None:
        ui(self).remove_content_msg_id(chat_id, message_id)

    def pop_content_msg_ids(self, chat_id: int) -> list:
        return ui(self).pop_content_msg_ids(chat_id)


class ListSnapMixin:
    """Снимки и записи сообщений — переход к хранилищу бота."""

    def list_snap_keep(self, *a, **k) -> str:
        return ui(self).list_snap_keep(*a, **k)

    def _snaps(self, chat: int | None = None):
        return ui(self)._snaps(chat)

    def list_snap_get(self, key: str, chat: int):
        return ui(self).list_snap_get(key, chat)

    def list_snap_expire_due(self, now=None):
        return ui(self).list_snap_expire_due(now)

    def list_msg_get(self, chat: int, mid: int):
        return ui(self).list_msg_get(chat, mid)

    def list_msg_all(self, chat: int | None = None):
        return ui(self).list_msg_all(chat)

    def list_msg_put(self, *a, **k) -> bool:
        return ui(self).list_msg_put(*a, **k)

    def list_msg_set_kb(self, chat: int, mid: int, sent: str, kb: str) -> None:
        ui(self).list_msg_set_kb(chat, mid, sent, kb)

    def list_msg_forget(self, chat: int, mid: int, drop_snaps: bool):
        return ui(self).list_msg_forget(chat, mid, drop_snaps)

    def list_msg_final(self, chat: int, mid: int) -> None:
        ui(self).list_msg_final(chat, mid)

    def list_msg_due(self, now=None, chat: int | None = None):
        return ui(self).list_msg_due(now, chat)

    def list_msg_due_one(self, chat: int, mid: int, now=None):
        return ui(self).list_msg_due_one(chat, mid, now)

    def list_msg_drop_note(self, chat: int, mid: int) -> None:
        ui(self).list_msg_drop_note(chat, mid)

    def list_msg_drop_notes(self, chat: int, mids) -> None:
        ui(self).list_msg_drop_notes(chat, mids)

    def list_msg_sweep(self, now=None) -> int:
        return ui(self).list_msg_sweep(now)

    def list_msg_drop_live(self) -> int:
        return ui(self).list_msg_drop_live()
