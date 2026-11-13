"""_question.py — событие «вопрос сервера ждёт ответа на шлюзе»: выпуск, снятие нити, выпуск на старте.

Сами вопросы — состояние документа (аплинк, администратор, почта), перехода ключей линка и копии
настроек, а не сообщения. Событие говорит человеку, что вопрос ждёт его: в чате бота шлюза его
открывает живое меню, без своего канала оно ждёт в терминале (`awg-bot events --pending`) и в
счётчике снимка. Нить события — раздел: новый вопрос того же раздела вытесняет прежнее событие, а
вопрос, переставший висеть (ответ любым путём, снятие ручной правкой или сервером), снимает ждущее —
говорить больше не о чем. Копия настроек — три раздела одного вопроса (из резервной копии, с прежнего
устройства, этого же шлюза до новой установки): вопрос другого вида снимает событие прежнего.

Выпуск без очереди (строка журнала у объекта без агента) снимать и читать нечего.
"""
from __future__ import annotations

from typing import Final, Iterable, Protocol, runtime_checkable

from awgbot.agent.kernel.events import ACKED, FAILED, NEW, Emitter, Event
from awgbot.proto import events as ev
from awgbot.proto import events_load

KIND: Final = ev.evt_gateway_question_pending
KEEP: Final = ("keep", "keep_dev", "keep_same")     # разделы вопроса о копии настроек
_AREA: Final = "gateway_question"                    # чтение последних событий — только этого имени
_LAST: Final = 200                                   # последних событий вопроса хватает с запасом: разделов семь


@runtime_checkable
class _Withdraws(Protocol):
    def withdraw(self, thread: str) -> int: ...


@runtime_checkable
class _Reads(Protocol):
    def recent(self, last: int = 20, area: str = "", before: int = 0) -> list[Event]: ...


def thread(section: str) -> str:
    """Нить события раздела — по записи каталога (её же считает очередь при выпуске)."""
    tpl = events_load.catalog()[KIND].resolved("").thread
    assert tpl is not None, KIND
    return tpl.key({"section": section}, "")


def withdraw(events: Emitter, *sections: str) -> None:
    """Вопрос разделов больше не висит: ждущие события их нитей сняты."""
    if isinstance(events, _Withdraws):
        for section in sections:
            events.withdraw(thread(section))


def withdraw_keep(events: Emitter, but: str = "") -> None:
    """Вопрос о копии настроек снят (`but` пусто) или сменил вид на `but`: события прочих видов сняты."""
    withdraw(events, *(s for s in KEEP if s != but))


def asked(events: Emitter, section: str) -> None:
    """Вопрос раздела повис и ждёт человека — событием."""
    if section in KEEP:
        withdraw_keep(events, section)
    events.emit(ev.evt_gateway_question_pending, "", {"section": section})


def announce(events: Emitter, sections: Iterable[str], *, again: bool) -> list[str]:
    """Висящие вопросы на старте процесса: событие о тех, о ком очередь ещё не говорит. Ждёт событие
    нити раздела — уже сказано. `again` False (обычный старт) — не повторяется и то, что очередь уже
    доставила (вопрос показан живым меню или подтверждён в терминале) или признала недоставляемым:
    меню висящего вопроса на обычном старте заново не открывается. True — после смены бота: прежний
    бот вопрос показывал, новый — ещё нет. Ответ — разделы, о которых выпущено."""
    latest: dict[str, Event] = {}
    if isinstance(events, _Reads):
        for row in events.recent(_LAST, _AREA):              # по порядку выпуска: последнее — свежее
            if row.kind == KIND:
                latest[row.thread] = row
    said = (NEW,) if again else (NEW, ACKED, FAILED)
    out: list[str] = []
    for section in sections:
        last = latest.get(thread(section))
        if last is not None and last.state in said:
            continue
        asked(events, section)
        out.append(section)
    return out
