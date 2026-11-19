"""_awaited.py — что ждёт человека на самом шлюзе: вопросы шлюза без бота и уведомления шлюза с ботом до /start.

Шлюз без бота (решение администратора либо снимок без адаптера Telegram) чата не имеет: о разделе документа,
копии настроек, ключах линка, которые он держит до ответа человека на нём, сервер говорит одним событием на
ожидание (`evt_gateway_answer_awaited`, вариант — раздел) и снимает ждущее, когда ожидание кончилось само. У шлюза
с ботом вопрос задаёт его бот — сервер молчит. «Нет данных» не превращается в «бота нет»: снимка с адаптерами
ещё не было — бот есть.

Уведомления, ждущие в очереди шлюза (`attn` снимка), — наоборот, только у шлюза с ботом, администратор которого
ещё не открыл диалог: у шлюза без бота очереди нет, и поле его снимка сервер не берёт. Нить события на слот и
раздел считает очередь по записи каталога; здесь она нужна только для снятия ждущего.
"""
from __future__ import annotations

import logging
from typing import Final, Iterable, Mapping

from awgbot.agent.kernel.events import Emitter
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto import events as ev
from awgbot.proto import events_load

log = logging.getLogger("awgbot.agent.slots")

# разделы документа, решения по которым ждут на шлюзе (те же, что у строки ожидания карточки)
SECTIONS: Final = ("uplink", "mail", "admin")
ATTN_MAX: Final = 999


def no_bot(ctx: Ctx, slot: int, snap: Snapshot | None) -> bool:
    """У шлюза слота своего бота нет: решение администратора или снимок, где адаптеров Telegram нет. Бот слота не
    прочитан — решения не знаем: судим только по снимку."""
    try:
        off = bool(ctx.parts.bot.bot(SlotId(int(slot))).off)
    except Exception as e:                                # noqa: BLE001 — решение не узнать: «нет данных»
        if ctx.live.tell_once(f"{int(slot)}:awaited_bot:{e}"):
            log.warning("slots: бот шлюза слота %s не прочитан: %s", slot, e)
        off = False
    if off:
        return True
    adapters = snap.adapters if snap is not None else None
    return adapters is not None and not any(a.p == ident.PROVIDER for a in adapters)


def attn(snap: Snapshot | None) -> int:
    """Сколько уведомлений ждёт в очереди шлюза по снимку; поля нет, оно вне предела — ноль: «не узнать» — не
    повод говорить."""
    got = snap.attn if snap is not None else None
    return got if isinstance(got, int) and 0 < got <= ATTN_MAX else 0


def thread(kind: str, variant: str, slot: int) -> str | None:
    tpl = events_load.catalog()[kind].resolved(variant).thread
    return None if tpl is None else tpl.key({"slot": {"id": int(slot)}}, variant)


def withdraw_answers(events: Emitter, slot: int, variants: Iterable[str]) -> None:
    for variant in variants:
        t = thread(ev.evt_gateway_answer_awaited, variant, slot)
        if t:
            events.withdraw(t)


def withdraw_unread(events: Emitter, slot: int) -> None:
    t = thread(ev.evt_gateway_notices_unread, "", slot)
    if t:
        events.withdraw(t)


def say_answer(events: Emitter, variant: str, slot: Mapping[str, object], fp: str = "") -> None:
    """Раздел `variant` ждёт решения человека на шлюзе; `fp` — отпечаток ключей, как в карточке (пусто — не
    называется)."""
    fields: dict[str, object] = {"slot": dict(slot)}
    if fp:
        fields["fp"] = fp
    # вариант — литералом на каждый раздел: место выпуска называет его из перечня записи каталога
    if variant == "uplink":
        events.emit(ev.evt_gateway_answer_awaited, "uplink", fields)
    elif variant == "mail":
        events.emit(ev.evt_gateway_answer_awaited, "mail", fields)
    elif variant == "admin":
        events.emit(ev.evt_gateway_answer_awaited, "admin", fields)
    elif variant == "keep":
        events.emit(ev.evt_gateway_answer_awaited, "keep", fields)
    else:
        raise ValueError(f"раздела {variant!r} у ожидания на шлюзе здесь нет")


def say_unread(events: Emitter, slot: Mapping[str, object], count: int) -> None:
    events.emit(ev.evt_gateway_notices_unread, "", {"slot": dict(slot), "count": int(count)})


__all__ = ["ATTN_MAX", "SECTIONS", "attn", "no_bot", "say_answer", "say_unread", "thread", "withdraw_answers",
           "withdraw_unread"]
