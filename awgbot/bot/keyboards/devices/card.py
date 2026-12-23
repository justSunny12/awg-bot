"""Клавиатуры карточек устройства пользователя и гостя: своё, своё переданное, от друга.

Кнопки, которыми карточка правит устройство, — те же данные, что в 4.2.x: кнопки уже показанных карточек остаются
рабочими. Ряд выдачи и «⬅️ Назад» карточки от друга у пользователя и гостя свои — их даёт раздел."""
from __future__ import annotations

from typing import Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import BlockCB, DelDeviceCB, DeviceCB, Menu
from awgbot.bot.keyboards import issue
from awgbot.render import blocks
from awgbot.render.devices import card as words
from awgbot.render.devices import terms

def _block(device: int, unblock: bool) -> ui.Button:
    if unblock:
        return (blocks.UNBLOCK, BlockCB(target="dev", action="menu_unblock", ref=device))
    return (blocks.BLOCK, BlockCB(target="dev", action="menu_block", ref=device))


def _delete(device: int) -> ui.Button:
    return (terms.DELETE, DelDeviceCB(device_id=device, stage="ask"))


def _edit(device: int) -> list[ui.Button]:
    return [(words.NAME, DeviceCB(action="edit_name", device_id=device)),
            (words.TRAFFIC, DeviceCB(action="edit_traffic", device_id=device))]


def own_kb(device: int, *, keyed: bool, handover: bool, unblock: bool) -> InlineKeyboardMarkup:
    """Своё у владельца: выдача (есть ключ), имя и предел, передача (есть ключ, кода нет) или новый код, блокировка
    или её снятие (`unblock` — стоит своя), удаление, «⬅️ Назад» в список."""
    transfer: ui.Button | None = None
    if handover:
        transfer = (words.REINVITE, DeviceCB(action="reinvite", device_id=device))
    elif keyed:
        transfer = (words.TRANSFER, DeviceCB(action="transfer", device_id=device))
    return ui.rows(issue.device_row(device) if keyed else None, _edit(device), [transfer, _block(device, unblock)],
                   _delete(device), ui.back(Menu(action="devices")))


def lent_kb(device: int) -> InlineKeyboardMarkup:
    """Своё переданное: выдачей и блокировкой управляет держатель — у владельца имя, предел и удаление."""
    return ui.rows(_edit(device), _delete(device), ui.back(Menu(action="devices")))


def held_kb(device: int, gen: Sequence[ui.Button], *, unblock: bool, back: ui.Cb) -> InlineKeyboardMarkup:
    """От друга: ряд выдачи `gen`, блокировка или её снятие и удаление, «⬅️ Назад» на `back`."""
    return ui.rows(list(gen), [_block(device, unblock), _delete(device)], ui.back(back))


def admin_kb(device: int, *, gen: bool, unblock: bool, back: ui.Cb) -> InlineKeyboardMarkup:
    """Карточка администратора: ряд выдачи (`gen` — ключ у сервера есть), правка, перенос и блокировка или её снятие
    (`unblock` — стоит ручная причина), удаление, «⬅️ Назад» — туда, откуда устройство видно."""
    return ui.rows(issue.device_row(device) if gen else None, _edit(device),
                   [(words.MOVE, DeviceCB(action="reassign", device_id=device)), _block(device, unblock)],
                   _delete(device), ui.back(back))


__all__ = ["admin_kb", "held_kb", "lent_kb", "own_kb"]
