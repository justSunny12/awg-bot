"""Клавиатура карточки профиля: условные ряды (снять паузу, новое приглашение), затем «⏱ Продлить» и «✏️ Изменить»,
«🇷🇺 РФ-доступ» и кнопка блокировки, устройства по одному, пока влезают в десять рядов, иначе «📱 Устройства: N», и
последним рядом «➕ Устройство» с «⬅️ Назад» к списку профилей."""
from __future__ import annotations

from typing import Any, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import BlockCB, ClientCB, Menu, RoutingCB
from awgbot.bot.keyboards import device_row
from awgbot.bot.keyboards.common import MAX_ROWS
from awgbot.render import blocks as block_words
from awgbot.render import chat
from awgbot.render.devices import terms as device_terms
from awgbot.render.profiles import card as words
from awgbot.render.profiles import terms


def admin_client_actions(profile: int, devices: Sequence[device_row.Row], *, resume: bool, reinvite: bool,
                         rf: bool, blocked: bool) -> InlineKeyboardMarkup:
    """`resume` — идёт приостановка, которую можно снять (не блокировкой «до снятия»); `reinvite` — приглашение
    не принято; `rf` — доступ через шлюзы профилю виден; `blocked` — есть ручные причины на профиле."""
    head: list[Any] = []
    if resume:
        head.append((chat.RESUME_PAUSE, ClientCB(action="resume_pause", client_id=profile)))
    if reinvite:
        head.append((words.REINVITE, ClientCB(action="regen_invite", client_id=profile)))
    head.append([(words.EXTEND, ClientCB(action="extend", client_id=profile)),
                 (terms.EDIT, ClientCB(action="edit", client_id=profile))])
    block = ((block_words.UNBLOCK, BlockCB(target="cli", action="menu_unblock", ref=profile)) if blocked
             else (block_words.BLOCK, BlockCB(target="cli", action="menu_block", ref=profile)))
    head.append([(words.RF, RoutingCB(action="panel", ref=profile)) if rf else None, block])
    rows = device_row.ordered(devices)
    room = MAX_ROWS - (len(head) + 1)          # ряды: уже собранные плюс «➕ Устройство / ⬅️ Назад»
    body: list[Any] = ([device_row.button(r) for r in rows] if len(rows) <= room
                       else [(words.devices_button(len(rows)), ClientCB(action="devices", client_id=profile))])
    return ui.rows(*head, *body,
                   [(device_terms.ADD, ClientCB(action="add_device", client_id=profile)), ui.back(Menu(action="clients"))])


__all__ = ["admin_client_actions"]
