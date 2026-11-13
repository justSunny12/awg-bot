"""
notes.py — часть пакета reserve агента (см. __init__): прежняя очередь заметок
о резерве (`pending_notes` в reserve.json). Заметки агента о резерве (Т-РА3,
Т-РА5, обход Telegram) — события очереди событий агента: доставку, повтор,
срок и конец эпизода держит она. Записи прежней очереди, оставшиеся на диске
после обновления, событий не несут (текст и флаги, полей нет) — шаблоном их не
перерисовать, а условие, при котором они были верны (открытая пересылка, тот же
эпизод обхода), к моменту обновления уже прошло: обновление шлюза идёт командой
сервера, а не во время переезда. Первый такт после обновления разбирает их
строкой журнала каждую и снимает ключ — без отправки. Файл правится под замком
`STORE_LOCK` раздела.
"""
from __future__ import annotations

from awgbot.agent.gw.reserve.section import STORE_LOCK, _write
from typing import Any

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
log: Any = None                                     # awgbot.domain.gateway.base.log
ReserveNotesMixin: Any = None                       # прежний класс-примесь: собирает прежний путь

HEAD_CHARS = 60                                     # начало текста записи — в строку журнала


def reserve_legacy_notes_drop(self) -> None:
    """Записи прежней очереди заметок — строкой журнала каждая (имя события и начало текста),
    ключ — прочь. Нет ключа — ничего не пишется."""
    with STORE_LOCK:
        cur = self.reserve_section()
        if "pending_notes" not in cur:
            return
        notes = cur.pop("pending_notes")
        for n in notes if isinstance(notes, list) else []:
            if not isinstance(n, dict):
                continue
            name = str(n.get("kind") or "") or "без имени события"
            if n.get("kind") and n.get("variant"):
                name += "." + str(n["variant"])
            log.warning("reserve: заметка прежней очереди не перенесена и не отправлена: %s, «%s»",
                        name, str(n.get("text") or "")[:HEAD_CHARS])
        _write(cur, self._RSV_STORE)
