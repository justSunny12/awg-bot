"""Показ одним заходом: живое меню (`nav`) и служебные сообщения (`content`), которые смена экрана читает и
меняет вместе.

Каждый заход в базу — скачок в поток и обратно, каждая транзакция записи — замок и коммит на диск. Смена экрана
трогает обе таблицы сразу, поэтому здесь они читаются и меняются одной транзакцией: меньше заходов, а то, что
должно быть согласовано (новое живое меню и снятое с учёта выданное), не расходится при сбое между шагами. Менять
нечего — транзакция остаётся чтением (`Db.lazy`).
"""
from __future__ import annotations

import sqlite3

from awgbot.bot.place import Place

from . import content, nav
from .db import Db


def _ask(cur: sqlite3.Cursor, chat: int, message: int | None) -> None:
    live = nav.read(cur, chat)
    asked = message if live is None else live
    if asked is not None:
        content.ask(cur, chat, asked)


def ask(db: Db, place: Place, message: int | None) -> None:
    """Живое меню (нет его — сообщение `message`) стало приглашением к вводу — служебное, пока ввод не кончится; уже на
    учёте или ставить нечего — без записи."""
    with db.lazy() as cur:
        _ask(cur, place.chat, message)


def edited(db: Db, place: Place, message: int, sweep: bool, menu: bool = False, *,
           asked: bool = False) -> tuple[int | None, list[int]]:
    """Сообщение `message` правкой стало новым экраном. Было живым меню и `sweep` — выданное не позже его забрано с
    учёта, и само оно (выданное или приглашение к вводу, из которого вышли кнопкой) больше не служебное; ответ — номера
    забранного, кроме него, — их убрать из чата. Не было живым, а стало местом (`menu`: экран с панелью) — живое теперь
    оно, прежнее и выданное им — первым и вторым в ответе: двух меню в чате не бывает. Иначе — (None, []); менять
    нечего — без записи. `asked` — новый экран — приглашение к вводу: той же транзакцией, что и снятое с учёта, оно
    служебное (`ask`)."""
    chat = place.chat
    with db.lazy() as cur:
        prev = nav.read(cur, chat)
        left: int | None = None
        keys: list[int] = []
        if prev == message:
            if sweep:
                keys = content.release(cur, chat, message)
        elif menu:
            nav.point(cur, chat, message)
            nav.remember(cur, chat, message)
            content.forget(cur, chat, message)
            if prev is not None:
                left, keys = prev, content.release(cur, chat, prev)
        if asked:
            _ask(cur, chat, message)
        return left, keys


def turn(db: Db, place: Place, message: int, *, live: bool = True, history: bool = True, keep: int | None = None,
         held: int | None = None, gone: int | None = None, same: bool = False) -> tuple[int | None, list[int]]:
    """Новое сообщение `message` в чате одной транзакцией.

    `live` — оно живое меню (`history` — и в истории меню; без неё — выход под содержимым, его уберёт уборка
    служебных, а не повторный /start). `held` — оно служебное: момент выдачи секрета, 0 — без секрета. `gone` —
    сообщение, которое вызывающий уже удалил из чата: прежним живым оно не считается, а указатель на него снят и
    без нового живого.

    Прежнее живое (кроме самого `message` и `gone`): выданное не позже его забрано с учёта, а если это не `keep`
    (его вызывающий превратил в след сам), снят и его собственный учёт. `same` — новое сообщение продолжает тот же
    экран (гайд): выданное, и само прежнее, если выдано им, остаётся на учёте до следующего экрана. Ответ — (прежнее живое, номера забранного
    выданного кроме прежнего); без `live` прежнее не трогается — (None, [])."""
    chat = place.chat
    with db.tx() as cur:
        prev = nav.read(cur, chat)
        if prev is not None and prev == gone:
            prev = None
            if not live:
                nav.clear(cur, chat)
        keys: list[int] = []
        if live:
            if prev != message:
                nav.point(cur, chat, message)
            if history:
                nav.remember(cur, chat, message)
            if prev is not None and prev != message and same:
                if prev != keep:
                    content.forget(cur, chat, prev)
            elif prev is not None and prev != message:
                keys = content.release(cur, chat, prev) if prev != keep else \
                    [k for k in content.take(cur, chat, prev) if k != prev]
        if held is not None:
            content.put(cur, chat, message, held)
    return (prev if live else None), keys


def take_held(db: Db, place: Place, *, left: bool = False) -> tuple[list[int], int | None]:
    """Уборка служебных: забрать их (в порядке выдачи) с учёта и назвать живое меню — одной транзакцией; служебных
    нет — без записи. `left` — живое меню вызывающий из чата уже убрал: указатель снят той же транзакцией, и живого
    в ответе нет."""
    with db.lazy() as cur:
        if left:
            nav.clear(cur, place.chat)
        return content.drain(cur, place.chat), nav.read(cur, place.chat)
