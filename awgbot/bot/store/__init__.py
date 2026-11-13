"""bot/store — хранилище бота (`ui.db`): живое меню чата, служебные сообщения к уборке,
история меню (nav), снимки списков событий и записи сообщений, которые их показывают
(listsnap). Следы интерфейса — не данные агента: база агента о них не знает. Гостю, основе
при возврате и в резервную копию они едут своей частью рядом с базой (common/uihand), в
журнал пары — нет.

Срок «👤 Меню пользователя» администратора второго сервера (peermenu) — тоже здесь, но только
памятью объекта хранилища: в файл он не пишется и перезапуск бота не переживает.

Файл — рядом с базой агента: у базы `bot.db` — `ui.db` в том же каталоге, у базы с
другим именем `<имя>.ui.db` (две базы в одном каталоге — два хранилища). Файл
переноса из прежней базы (TRANSFER_TAG, bot/store/transfer) — рядом же; его забирает
первое открытие. Там же — файл приёма следов от другого хранилища (INTAKE_TAG,
bot/store/intake: гостю из пакета резерва, основе при возврате, при восстановлении копии);
его забирает ближайшее открытие. Где лежат файлы, решает шов прежних слоёв (common/uiport): база
прежнего слоя подписывается на коммиты хранилища своего файла, а само хранилище
ставит себя туда при импорте — нижние слои бота не импортируют.

Один объект хранилища на файл в процессе (`for_base`, `of`): замок и подписчики
коммита у всех обращений одни. Обработчики берут хранилище по своим сервисам
(`of(services)`) или, переведённые на клиента агента, из данных диспетчера (`store`);
методы — синхронные, в потоке (call).
"""
from __future__ import annotations

import threading
from typing import Any

from awgbot.common import uiport

from . import intake, listsnap, marks, nav, peermenu, transfer
from ._db import COUNTERS, DATA, CommitHook, Files
from .listsnap import msgs as _msgs
from .listsnap import snaps as _snaps

TRANSFER_TAG = uiport.TRANSFER_TAG
INTAKE_TAG = uiport.INTAKE_TAG
paths_for_base = uiport.paths_for_base         # где лежат файлы при базе — общее с прежним слоем

_stores: dict[str, "Store"] = {}
_stores_lock = threading.Lock()


class Store:
    """Хранилище бота над одним файлом; методы — прежние имена базы."""

    def __init__(self, path: str, transfer_path: str = "", *, intake_path: str = "",
                 busy_ms: int | None = None) -> None:
        self.path = str(path)
        self.transfer_path = str(transfer_path)
        self.intake_path = str(intake_path)
        take = self._take if (transfer_path or intake_path) else None
        self.files = Files(self.path, take) if busy_ms is None else Files(self.path, take, busy_ms=busy_ms)
        self.files.on_commit(lambda kind: uiport.committed(self.path, kind))   # подписчики базы при файле
        self._peer_menu = peermenu.PeerMenu()            # память процесса, не файл (store/peermenu)

    def _take(self, c) -> None:
        """При открытии: файл переноса из прежней базы, затем файл приёма от другого хранилища
        (приём после переноса: его область решает, что останется от перенесённого)."""
        if self.transfer_path:
            transfer.take(c, self.transfer_path)
        if self.intake_path:
            intake.take(c, self.intake_path)

    def on_commit(self, fn: CommitHook) -> None:
        """fn(вид) — после коммита каждой внешней транзакции хранилища (DATA / COUNTERS)."""
        self.files.on_commit(fn)

    def drop_hook(self, fn: CommitHook) -> None:
        self.files.drop_hook(fn)

    # ── живое меню, история, служебные сообщения ─────────────────────────────

    def get_nav_message_id(self, chat_id: int) -> int | None:
        return nav.get(self.files, chat_id)

    def nav_touch(self, chat_id: int, message_id: int) -> int | None:
        return nav.touch(self.files, chat_id, message_id)

    def set_nav_message_id(self, chat_id: int, message_id: Any) -> None:
        nav.set_message(self.files, chat_id, message_id)

    def pop_nav_history(self, chat_id: int) -> list:
        return nav.pop_history(self.files, chat_id)

    def add_content_msg_id(self, chat_id: int, message_id: int) -> None:
        nav.add_content(self.files, chat_id, message_id)

    def remove_content_msg_id(self, chat_id: int, message_id: int) -> None:
        nav.remove_content(self.files, chat_id, message_id)

    def pop_content_msg_ids(self, chat_id: int) -> list:
        return nav.pop_content(self.files, chat_id)

    # ── отметки интерфейса (store/marks) ─────────────────────────────────────

    def question_msg_put(self, section: str, chat_id: int, message_id: int, text: str = "", tag: str = "") -> None:
        """Вопрос с сервера раздела `section` показан этим сообщением (`tag` — отпечаток показа)."""
        marks.put(self.files, f"q:{section}", chat_id, message_id, text, tag)

    def question_msg_take(self, section: str, tag: str = "") -> tuple[int, int, str] | None:
        return marks.take(self.files, f"q:{section}", tag)

    def question_msg_drop(self, section: str) -> None:
        marks.drop(self.files, f"q:{section}")

    def restart_wait_put(self, chat_id: int, message_id: int) -> None:
        """Обещание «бот перезапускается» — это сообщение; исполнит новый процесс."""
        marks.put(self.files, "restart_wait", chat_id, message_id)

    def restart_wait_take(self) -> tuple[int, int] | None:
        got = marks.take(self.files, "restart_wait")
        return None if got is None else (got[0], got[1])

    # ── срок «👤 Меню пользователя» (store/peermenu) ─────────────────────────

    def peer_menu_on(self, uid: int) -> None:
        """Администратор второго сервера `uid` открыл меню пользователя: полчаса он здесь — пользователь."""
        self._peer_menu.on(uid)

    def peer_menu_off(self, uid: int) -> None:
        self._peer_menu.off(uid)

    def peer_menu_active(self, uid: int) -> bool:
        """Сессия меню пользователя у `uid` ещё идёт; истёкшая снимается этим же чтением."""
        return self._peer_menu.active(uid)

    # ── снимки списков ───────────────────────────────────────────────────────

    def list_snap_keep(self, chat: int, role: str, title: str, rows: list[str], back: str = "",
                       new: bool = False, n: int | None = None, missing: int = 0, tail_note: str = "") -> str:
        """Положить снимок списка; вернуть его ключ (пусто — не записан: строка журнала,
        хвост у вызывающего останется текстом). n — сколько элементов на деле (шапка);
        missing — сколько их источник не передал строками (в журнале здесь их нет);
        tail_note — чем кончить строку «… и ещё N — …» вместо текста по умолчанию
        (вызывающий знает, где остальное)."""
        try:
            return self._snap_keep(chat, role, title, rows, back, new, n, max(0, int(missing or 0)),
                                   str(tail_note or ""))
        except Exception as e:                                # noqa: BLE001 — снимок не должен ронять итог
            _snaps.log.error("lists: снимок «%s» не записан: %s", title, e)
            return ""

    def _snap_keep(self, chat, role, title, rows, back, new, n, missing, tail_note) -> str:
        return _snaps.keep(self.files, chat, role, title, rows, back, new, n, missing, tail_note)

    def _snaps(self, chat: int | None = None) -> list[tuple[str, dict]]:
        return _snaps.snaps(self.files, chat)

    def list_snap_get(self, key: str, chat: int) -> dict | None:
        return _snaps.get(self.files, key, chat)

    def list_snap_expire_due(self, now=None) -> list[tuple[str, int]]:
        return _snaps.expire_due(self.files, now)

    # ── записи сообщений ─────────────────────────────────────────────────────

    def list_msg_get(self, chat: int, mid: int) -> dict | None:
        return _msgs.get(self.files, chat, mid)

    def list_msg_all(self, chat: int | None = None) -> list[dict]:
        return _msgs.all_of(self.files, chat)

    def list_msg_put(self, chat: int, mid: int, sent: str, html: str, kb: str | None,
                     keys: list[str], note: str | None, cap: bool | None = None) -> bool:
        return _msgs.put(self.files, chat, mid, sent, html, kb, keys, note, cap)

    def list_msg_set_kb(self, chat: int, mid: int, sent: str, kb: str) -> None:
        _msgs.set_kb(self.files, chat, mid, sent, kb)

    def list_msg_forget(self, chat: int, mid: int, drop_snaps: bool) -> list[str]:
        return _msgs.forget(self.files, chat, mid, drop_snaps)

    def list_msg_final(self, chat: int, mid: int) -> None:
        _msgs.final(self.files, chat, mid)

    def list_msg_due(self, now=None, chat: int | None = None) -> list[dict]:
        return _msgs.due(self.files, now, chat)

    def list_msg_due_one(self, chat: int, mid: int, now=None) -> dict | None:
        return _msgs.due_one(self.files, chat, mid, now)

    def list_msg_drop_note(self, chat: int, mid: int) -> None:
        _msgs.drop_note(self.files, chat, mid)

    def list_msg_drop_notes(self, chat: int, mids) -> None:
        for mid in mids:
            _msgs.drop_note(self.files, chat, int(mid))

    def list_msg_sweep(self, now=None) -> int:
        return _msgs.sweep(self.files, now)

    def list_msg_drop_live(self) -> int:
        return _msgs.drop_live(self.files)

    # ── выгрузка и приём ─────────────────────────────────────────────────────

    def export(self, *, full: bool = False) -> dict:
        """Содержимое видом файла переноса (bot/store/transfer): без full — живое меню и
        служебные сообщения чатов, full — всё."""
        with self.files.read() as c:
            return transfer.export(c, full=full)

    def load(self, data: dict, *, replace: bool = False) -> dict[str, int]:
        """Принять выгрузку (вид — bot/store/transfer); replace — её чаты и записи заменяют
        свои. Не тот вид — ValueError, ничего не записано."""
        why = transfer.check(data)
        if why:
            raise ValueError(why)
        with self.files.tx() as c:
            return transfer.apply(c, data, replace=replace)


def for_base(db_path: str) -> Store:
    """Хранилище бота при базе агента по её пути: один объект на файл в процессе."""
    path, moved = paths_for_base(db_path)
    with _stores_lock:
        st = _stores.get(path)
        if st is None:
            st = _stores[path] = Store(path, moved, intake_path=uiport.intake_for_base(db_path))
        return st


def of(services: Any) -> Store:
    """Хранилище бота по сервисам обработчика (рядом с их базой). Файла не открывает.
    Обработчик, переведённый на клиента агента, сервисов не держит: помощникам навигации он
    отдаёт само хранилище (`store` в данных диспетчера) — оно и возвращается."""
    if isinstance(services, Store):
        return services
    return for_base(services.db.path)


# прежние слои зовут хранилище через шов, не импортируя бота
uiport.provide(for_base)

__all__ = ["Store", "for_base", "of", "paths_for_base", "listsnap", "DATA", "COUNTERS", "TRANSFER_TAG", "INTAKE_TAG"]
