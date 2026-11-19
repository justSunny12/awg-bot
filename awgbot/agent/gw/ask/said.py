"""said.py — о каких вопросах очередь событий уже говорит.

Сами вопросы — состояние владельцев (документ, смена ключей, копия настроек), а не сообщения; событие говорит
человеку, что вопрос ждёт его. Нить события — раздел: и «вопрос ждёт», и «вопрос снят» лежат в одной нити
`gateway_question:{section}`, поэтому последняя строка нити отвечает, о чём очередь говорит сейчас: строка «ждёт» —
вопрос показан или ждёт показа, строка «снят» или строк нет — о вопросе молчат.

Читать очередь модулю нечем, кроме этого порта: у модуля есть только выпуск (`Base.events`). Порт исполняет очередь
событий процесса (`kernel.events.Events.recent`); последних строк области `gateway_question` хватает с запасом —
разделов семь, у каждого живая строка одна.
"""
from __future__ import annotations

from typing import Final, Mapping, Protocol

from awgbot.agent.gw.ask.model import Section
from awgbot.agent.kernel.events import Row
from awgbot.proto import events as ev
from awgbot.proto import events_load

PENDING: Final = ev.evt_gateway_question_pending
CLOSED: Final = ev.evt_gateway_question_closed
AREA: Final = "gateway_question"                     # область каталога: начало имён обеих записей
LAST: Final = 200                                    # последних строк области — с запасом на семь разделов


class Said(Protocol):
    """Чтение последних строк очереди событий: по порядку выпуска, `area` — только этой области каталога."""

    def recent(self, last: int, area: str = "", before: int = 0) -> tuple[Row, ...]: ...


def thread(section: Section) -> str:
    """Нить раздела — по записи каталога (её же считает очередь при выпуске)."""
    tpl = events_load.catalog()[PENDING].resolved("").thread
    if tpl is None:
        raise RuntimeError(f"у записи {PENDING} нет нити")
    return tpl.key({"section": section}, "")


def latest(queue: Said) -> Mapping[str, Row]:
    """Последняя строка каждой нити вопросов (по порядку выпуска: последняя — свежая)."""
    out: dict[str, Row] = {}
    for row in queue.recent(LAST, AREA):
        if row.kind in (PENDING, CLOSED) and row.thread:
            out[row.thread] = row
    return out


def spoken(rows: Mapping[str, Row], section: Section) -> Row | None:
    """Строка «вопрос ждёт» раздела, если очередь о нём говорит; иначе `None`."""
    row = rows.get(thread(section))
    return row if row is not None and row.kind == PENDING else None


__all__ = ["AREA", "CLOSED", "LAST", "PENDING", "Said", "latest", "spoken", "thread"]
