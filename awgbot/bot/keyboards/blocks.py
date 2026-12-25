"""Клавиатуры ручной блокировки — общие у профиля и устройства: экран блокировки с тумблерами и выбор, какую из
ручных причин снять.

Состояние тумблеров живёт в данных кнопок (`kind` — уведомление, `days` — приостановка: `0` до снятия, `-1` без
неё), а не в диалоге: экран переживает перезапуск бота, и чужой открытый ввод его не сбивает. Данные кнопок — те
же, что в 4.2.x: кнопки уже показанных сообщений остаются рабочими.
"""
from __future__ import annotations

from typing import Iterable

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import BlockCB
from awgbot.bot.keyboards.common import notify_toggle
from awgbot.render import blocks as words
from awgbot.render import chat

ADMIN = "admin_"          # причина в коде агента — «admin_silent»; в данных кнопки — «silent», как в 4.2.x


EVERY = "all"             # снять все ручные причины разом


def kind_of(reason: str) -> str:
    """Причина агента → вид в данных кнопки: `admin_silent` → `silent`, `user` → `user`."""
    return reason.removeprefix(ADMIN)


def block_kb(target: str, ref: int, *, pause: bool | None, notify: bool) -> InlineKeyboardMarkup:
    """Экран блокировки цели `target` (`cli` | `dev`) с номером `ref`: тумблер приостановки (`None` — ряда нет:
    у устройства и у подписки без срока), тумблер «уведомить», затем «✖️ Отмена» и «🔒 Заблокировать»."""
    kind = "notified" if notify else "silent"
    days = 0 if pause else -1

    def menu(k: str, d: int) -> BlockCB:
        return BlockCB(target=target, action="menu_block", ref=ref, kind=k, days=d)

    return ui.rows(
        (words.pause_toggle(bool(pause)), menu(kind, -1 if pause else 0)) if pause is not None else None,
        notify_toggle(notify, menu("silent" if notify else "notified", days)),
        [(chat.CANCEL, BlockCB(target=target, action="cancel", ref=ref)),
         (words.BLOCK, BlockCB(target=target, action="block", ref=ref, kind=kind, days=days))])


def block_unblock_reasons(target: str, ref: int, reasons: Iterable[str]) -> InlineKeyboardMarkup:
    """Выбор ручной причины для снятия: стоящие причины по порядку таблицы слов, «🔓 Снять все» — когда их больше
    одной, «⬅️ Отмена» последней. Одну причину снимают сразу, без этого экрана, — решает вызывающий."""
    got = set(reasons)
    active = [code for code in words.MANUAL_LABELS if code in got]
    return ui.rows(
        *[(words.MANUAL_LABELS[code], BlockCB(target=target, action="unblock", ref=ref, kind=kind_of(code)))
          for code in active],
        (words.UNBLOCK_ALL, BlockCB(target=target, action="unblock", ref=ref, kind=EVERY)) if len(active) > 1
        else None,
        (chat.CONFIRM_CANCEL, BlockCB(target=target, action="cancel", ref=ref)))


def block_rows(target: str, ref: int, cancel: tuple[str, ui.Cb], *, pause: bool | None, notify: bool) -> str:
    """То же рядами слоя."""
    kind, days = ("notified" if notify else "silent"), (0 if pause else -1)

    def menu(k: str, d: int) -> BlockCB:
        return BlockCB(target=target, action="menu_block", ref=ref, kind=k, days=d)

    return (ui.row((words.pause_toggle(bool(pause)), menu(kind, -1 if pause else 0)) if pause is not None else None,
                   notify_toggle(notify, menu("silent" if notify else "notified", days)))
            + ui.row((words.BLOCK, BlockCB(target=target, action="block", ref=ref, kind=kind, days=days)), cancel))


def unblock_rows(target: str, ref: int, reasons: Iterable[str], cancel: tuple[str, ui.Cb]) -> str:
    """Ручные причины по порядку таблицы слов, под ними «🔓 Снять все» и «Отмена»."""
    got = set(reasons)
    return (ui.row(*((label, BlockCB(target=target, action="unblock", ref=ref, kind=kind_of(code)))
                     for code, label in words.MANUAL_SHORT.items() if code in got))
            + ui.row((words.UNBLOCK_ALL, BlockCB(target=target, action="unblock", ref=ref, kind=EVERY)), cancel))


__all__ = ["EVERY", "block_kb", "block_rows", "block_unblock_reasons", "kind_of", "unblock_rows"]
