"""line.py — слот чужой линии («голая карточка»): вход по первому слову шлюза, выход первым `hello` линии сервера.

Состояние — ключ `gwlink_line_N` (`store.state.Line`); нет ключа — слот пригоден. Пишет его только канал: вход —
приветствие формы 5.x другой линии (выпуск и линия из приветствия) либо приветствие чужой формы (линии нет, выпуск
в нём не виден); выход — первое `hello` линии сервера, в той же транзакции, что открытие сессии. Каждому слоту,
перенесённому с 4.2.x, ключ кладёт программа переноса (`told = false`): такое состояние событий не даёт — ни входа,
ни отбоя; о шлюзах в ходе обновления говорит переходный пакет.

Событие `evt_gateway_line_other` — на смену состояния (вход, другой выпуск или линия, другая форма), не на каждое
переподключение: смену держит сам ключ. Отбой `evt_gateway_line_back` — только если вход давал событие (`told`).
Строка журнала об ответе «нужен выпуск» и о молчаливом закрытии — раз на смену состояния за процесс (отметка
памяти по самому состоянию).
"""
from __future__ import annotations

import logging
import re
from typing import Final

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.store.state import Line
from awgbot.agent.wire.gwchan.kinds import First
from awgbot.proto.release import LINE, VERSION

log = logging.getLogger("awgbot.agent.slots")

OTHER: Final = "evt_gateway_line_other"
BACK: Final = "evt_gateway_line_back"
_VER: Final = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){2,3}")


def ver(text: str) -> tuple[int, ...]:
    """Выпуск или линия числами для сравнения; не по форме — пусто (меньше любого)."""
    return tuple(int(x) for x in text.split(".")) if _VER.fullmatch(text) else ()


def need_of(first: First) -> tuple[str, bool]:
    """Какой выпуск нужен и кому обновляться: линия шлюза новее — серверу до неё (`gateway = False`), иначе —
    шлюзу до выпуска этого сервера."""
    if ver(first.line) > ver(LINE):
        return first.line, False
    return VERSION, True


def _name(ctx: Ctx, slot: int) -> str:
    row = ctx.store.rows.get(int(slot))
    return "" if row is None else _slot.device_name(ctx, row.device)


def _mark(ctx: Ctx, slot: int, rec: Line) -> bool:
    """Строка журнала об этом состоянии — первая за процесс."""
    return ctx.live.tell_once(f"{int(slot)}:line:{rec.version}:{rec.line}:{rec.need}:{rec.gateway}")


def _same(a: Line, b: Line) -> bool:
    return (a.version, a.line, a.need, a.gateway) == (b.version, b.line, b.need, b.gateway)


def other(ctx: Ctx, slot: int, first: First) -> Line:
    """Приветствие формы 5.x другой линии: записать состояние, событие — на смену. Ответ — нынешнее состояние."""
    need, gateway = need_of(first)
    with ctx.store.tx(immediate=True):
        was = ctx.store.state.line(int(slot))
        rec = Line(version=first.version, line=first.line, need=need, gateway=gateway,
                   since=was.since if was is not None and was.since else ctx.clock.moment(), told=True)
        changed = was is None or not _same(was, rec)
        if changed:
            ctx.store.state.line_put(int(slot), rec)
            ctx.events.emit(OTHER, "gateway" if gateway else "server",
                            {"slot": _slot.ref(slot, _name(ctx, slot)), "version": first.version, "need": need})
    if _mark(ctx, slot, rec):
        log.info("slots: шлюз слота %s на другой линии (выпуск %s, линия %s) — ответ «нужен выпуск %s»%s", slot,
                 first.version, first.line, need, "" if changed else ", состояние прежнее")
    return rec


def foreign(ctx: Ctx, slot: int) -> Line:
    """Приветствие чужой формы: состояние с линией `None` (уже такое, в том числе положенное переносом, — без
    записи и без события), событие на смену — без выпуска. Ответ — нынешнее состояние."""
    with ctx.store.tx(immediate=True):
        was = ctx.store.state.line(int(slot))
        if was is not None and was.line is None:
            rec = was
            changed = False
        else:
            rec = Line(version=None, line=None, need=VERSION, gateway=True,
                       since=was.since if was is not None and was.since else ctx.clock.moment(), told=True)
            changed = True
            ctx.store.state.line_put(int(slot), rec)
            ctx.events.emit(OTHER, "gateway", {"slot": _slot.ref(slot, _name(ctx, slot)), "need": VERSION})
    if _mark(ctx, slot, rec):
        log.info("slots: шлюз слота %s пришёл приветствием чужой формы — закрываю молча%s", slot,
                 "" if changed else ", состояние прежнее")
    return rec


def back(ctx: Ctx, slot: int, version: str) -> None:
    """Первое `hello` линии сервера — в транзакции открытия сессии: состояние снять, отбой — если вход его давал."""
    was = ctx.store.state.line(int(slot))
    if was is None:
        return
    ctx.store.state.line_put(int(slot), None)
    if was.told:
        ctx.events.emit(BACK, "", {"slot": _slot.ref(slot, _name(ctx, slot)), "version": version})
    log.info("slots: шлюз слота %s снова на линии сервера (выпуск %s)", slot, version)


__all__ = ["BACK", "OTHER", "back", "foreign", "need_of", "other", "ver"]
