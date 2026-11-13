"""_awaited.py — сервер о слоте шлюза без своего бота: что ждёт человека на самом шлюзе.

У шлюза с ботом вопрос (раздел документа, ключи линка, настройки из резервной копии) и
непрочитанные уведомления человек видит в чате бота шлюза — сервер о них молчит. У шлюза без
бота чата нет: сервер говорит одним событием на ожидание и снимает ждущее, когда ожидание
кончилось само (ответили, вопрос сменился, слот снят) — нить события на слот и раздел.

«Шлюз без бота» — то же правило, по которому карточка слота выбирает между чатом бота шлюза и
командой на шлюзе (`gwsnapshot.without_bot`): «нет данных» не превращается в «бота нет».
"""
from __future__ import annotations

from typing import Any, Final, Iterable, Mapping, Protocol, runtime_checkable

from awgbot.agent.kernel.events import Emitter
from awgbot.common.gwchan import gwsnapshot
from awgbot.proto import events as ev
from awgbot.proto import events_load

# разделы документа, решение по которым ждут на шлюзе (те же, что у строк ожидания карточки)
SECTIONS: Final = ("uplink", "mail", "admin")
ATTN_MAX: Final = 999                   # счётчик снимка за пределом — не число непрочитанного, а мусор


@runtime_checkable
class _Withdraws(Protocol):
    def withdraw(self, thread: str) -> int: ...


def no_bot(off: bool, caps: Iterable[str] | None, snap: Any) -> bool:
    """У шлюза слота своего бота нет (решение администратора или снимок новой формы без бота)."""
    return bool(gwsnapshot.without_bot(off, caps, snap))


def attn(snap: Any) -> int:
    """Сколько уведомлений ждёт прочтения на шлюзе по принятому снимку; поля нет, оно не целое
    или вне предела — ноль: «не узнать» — не повод говорить."""
    got = snap.get("attn") if isinstance(snap, Mapping) else None
    if not isinstance(got, int) or isinstance(got, bool) or not 0 < got <= ATTN_MAX:
        return 0
    return got


def _thread(kind: str, variant: str, slot: int) -> str:
    """Нить события о слоте — по записи каталога (её же считает очередь при выпуске)."""
    tpl = events_load.catalog()[kind].resolved(variant).thread
    assert tpl is not None, kind
    return tpl.key({"slot": {"id": int(slot)}}, variant)


def answer_thread(slot: int, variant: str) -> str:
    return _thread(ev.evt_gateway_answer_awaited, variant, slot)


def unread_thread(slot: int) -> str:
    return _thread(ev.evt_gateway_notices_unread, "", slot)


def withdraw(events: Emitter, thread: str) -> None:
    """Снять ждущее событие нити. Выпуск без очереди (строка журнала) снимать нечего."""
    if isinstance(events, _Withdraws):
        events.withdraw(thread)


def withdraw_answers(events: Emitter, slot: int, variants: Iterable[str]) -> None:
    for variant in variants:
        withdraw(events, answer_thread(slot, variant))


def withdraw_slot(events: Emitter, slot: int) -> None:
    """Слот снят: всё, что ждало о нём, — прочь."""
    withdraw_answers(events, slot, events_load.catalog()[ev.evt_gateway_answer_awaited].variants)
    withdraw(events, unread_thread(slot))


def say_answer(events: Emitter, variant: str, slot: Mapping[str, object], fp: str = "") -> None:
    """Раздел `variant` ждёт решения человека на шлюзе; `fp` — отпечаток, как в карточке слота
    (пусто — не называется)."""
    fields: dict[str, object] = {"slot": dict(slot)}
    if fp:
        fields["fp"] = fp
    if variant == "uplink":
        events.emit(ev.evt_gateway_answer_awaited, "uplink", fields)
    elif variant == "mail":
        events.emit(ev.evt_gateway_answer_awaited, "mail", fields)
    elif variant == "admin":
        events.emit(ev.evt_gateway_answer_awaited, "admin", fields)
    elif variant == "link":
        events.emit(ev.evt_gateway_answer_awaited, "link", fields)
    elif variant == "keep":
        events.emit(ev.evt_gateway_answer_awaited, "keep", fields)
    else:
        raise ValueError(f"раздела {variant!r} у ожидания на шлюзе нет")


def say_unread(events: Emitter, slot: Mapping[str, object], count: int) -> None:
    """На шлюзе без своего канала `count` уведомлений ждут прочтения."""
    events.emit(ev.evt_gateway_notices_unread, "", {"slot": dict(slot), "count": int(count)})
