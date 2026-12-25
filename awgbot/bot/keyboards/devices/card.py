"""Кнопки карточки устройства в тексте экрана: ряды и слова у своих строк — своё, своё переданное, от друга и у
администратора.

Кнопки, которыми карточка правит устройство, — те же данные, что в 4.2.x: кнопки уже показанных карточек остаются
рабочими. Ряд выдачи у пользователя и гостя свой — его даёт раздел."""
from __future__ import annotations

from typing import Sequence

from awgbot.bot import ui
from awgbot.bot.callbacks import BlockCB, DelDeviceCB, DeviceCB
from awgbot.bot.keyboards import issue
from awgbot.render import blocks
from awgbot.render.devices import card as words
from awgbot.render.devices import terms

Pair = tuple[str, ui.Cb]


def _block(device: int, unblock: bool) -> Pair:
    if unblock:
        return (blocks.UNBLOCK, BlockCB(target="dev", action="menu_unblock", ref=device))
    return (blocks.BLOCK, BlockCB(target="dev", action="menu_block", ref=device))


def _delete(device: int) -> Pair:
    return (terms.DELETE, DelDeviceCB(device_id=device, stage="ask"))


def _name(device: int) -> Pair:
    return (words.NAME, DeviceCB(action="edit_name", device_id=device))


def tune(device: int) -> str:
    """«лимит» у расхода."""
    return ui.word(words.LIMIT, DeviceCB(action="edit_traffic", device_id=device))


def switch(device: int, on: bool) -> str:
    """Глагол у доступа через шлюзы; `on` — как сейчас."""
    return ui.word(words.RF_OFF if on else words.RF_ON, DeviceCB(action="rf_off" if on else "rf_on", device_id=device))


def again(device: int) -> str:
    """«новое» у приглашения, которое ждёт активации."""
    return ui.word(words.AGAIN, DeviceCB(action="reinvite", device_id=device))


def own(device: int, gen: Sequence[Pair], *, transfer: bool, unblock: bool) -> str:
    """Своё: выдача `gen` (ключа нет — пусто), имя и передача, блокировка или её снятие (`unblock` — стоит своя),
    удаление."""
    return (ui.row(*gen) + ui.row(_name(device), (words.MOVE, DeviceCB(action="transfer", device_id=device)) if transfer else None)
            + ui.row(_block(device, unblock), (*_delete(device), "danger")))


def lent(device: int) -> str:
    """Своё переданное: выдачей и блокировкой управляет держатель."""
    return ui.row(_name(device), (*_delete(device), "danger"))


def held(device: int, gen: Sequence[Pair], *, unblock: bool) -> str:
    """От друга: выдача, блокировка или её снятие, удаление."""
    return ui.row(*gen) + ui.row(_block(device, unblock), (*_delete(device), "danger"))


def door(device: int) -> DeviceCB:
    """Карточка — шаг пути у экранов под ней."""
    return DeviceCB(action="open", device_id=device)


def admin(device: int, *, gen: bool, unblock: bool) -> str:
    """У администратора: выдача (`gen` — ключ у сервера есть), имя и передача в другой профиль, блокировка или её снятие
    (`unblock` — стоит ручная причина), удаление."""
    return ((ui.row(*issue.device_row(device)) if gen else "")
            + ui.row(_name(device), (words.MOVE, DeviceCB(action="reassign", device_id=device)))
            + ui.row(_block(device, unblock), (*_delete(device), "danger")))


__all__ = ["admin", "again", "door", "held", "lent", "own", "switch", "tune"]
