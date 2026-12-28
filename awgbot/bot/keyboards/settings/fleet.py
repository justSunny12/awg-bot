"""fleet.py — кнопки обновления парка: рисует их экран «⬆️ Обновления», живое сообщение хода и уведомления, разбирает —
модуль действий раздела.

Выпуск несёт только кнопка, у которой он показан: начать можно лишь тот, что человек видел. Прежние данные без выпуска
(`upd:install`, `upd:retry`) разбираются теми же классами."""
from __future__ import annotations

from typing import Final

from awgbot.bot import ui
from awgbot.bot.callbacks import Menu, NoteCB, UpdateCB
from awgbot.render import chat, notice

OPEN: Final = "install"                  # доступный выпуск: с главной и из уведомления
BEGIN: Final = "go"
RETRY: Final = "retry"
MUTE: Final = "mute"
MENU: Final = "menu"
SHUT: Final = "cancel"                 # «Отмена» вопроса прежних выпусков: вопроса больше нет
GW_RETRY: Final = "gw_retry"             # повтор одного шлюза — кнопка уведомления (`NoteCB`)


def start(label: str, tag: str) -> str:
    """Ряд «⬆️ Обновить до vX»."""
    return ui.row((label, UpdateCB(action=BEGIN, tag=tag)))


def release(label: str, tag: str) -> str:
    """Под списком изменений доступного выпуска: начать ход (нельзя — пусто) и назад на главную."""
    return ui.row((label, UpdateCB(action=BEGIN, tag=tag)) if tag else None, (chat.BACK, Menu(action="main")))


def retry() -> str:
    """Ряд «🔁 Повторить» — ход заново или возврат шлюзов вслед за сервером."""
    return ui.row((notice.RETRY, UpdateCB(action=RETRY)))


def gateway(slot: int) -> NoteCB:
    return NoteCB(kind=GW_RETRY, ref=int(slot))


__all__ = ["BEGIN", "GW_RETRY", "MENU", "MUTE", "OPEN", "RETRY", "SHUT", "gateway", "release", "retry", "start"]
