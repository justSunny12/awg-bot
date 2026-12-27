"""Кнопки «🔧 Сервис»: перезапуски с вопросом, переезд по его стадии, «🔑 Ключи линка», выбор пояса.

Кнопки переезда и ключей линка ведут в свои разделы (`mig`, `lk`): здесь они только рисуются. Кнопка «да» перезапуска —
ключ вопроса с «!»: без открытого вопроса она устаревшая.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.settings.model import TIMEZONE
from awgbot.bot import ui
from awgbot.bot.callbacks import CancelCB, SetCB
from awgbot.bot.keyboards.settings import terms
from awgbot.render import chat
from awgbot.render.settings import service as words

SEC: Final = terms.SERVICE
LINK_KEYS: Final = "lk"
AWG: Final = "awg"
BOT: Final = "bot"
ARROWS: Final = "arrows"                                          # тумблер «↑ и ↓ у трафика»: настройка показа бота
YES: Final = "!"
OFFSETS: Final = tuple(f"UTC+{h}" for h in range(2, 8))           # пояса, которые выбирают одним касанием


def do(key: str) -> SetCB:
    return SetCB(sec=SEC, act="do", key=key)


def _cancel() -> tuple[str, CancelCB]:
    return chat.NO, CancelCB(kind=terms.kind(SEC))


def restarts() -> str:
    return ui.row((words.RESTART_AWG, do(AWG)), (words.RESTART_BOT, do(BOT)))


def start() -> str:
    """Переезд подготовлен: второй интерфейс поднят."""
    return ui.row((words.START, terms.mig(terms.START)))


def running(*, driven: bool) -> str:
    """Переезд идёт: завершить или отменить; начатый сменой ядра (`driven`) не отменяется."""
    return ui.row((words.FINISH, terms.mig(terms.FINISH)), None if driven else (words.CANCEL, terms.mig(terms.CANCEL)))


def link_keys(offered: bool) -> str:
    return ui.row((words.KEYS, SetCB(sec=LINK_KEYS, act="do", key="pick"))) if offered else ""


def ask(key: str, *, danger: bool) -> str:
    """Ряд вопроса о перезапуске: «Перезапустить» слева, «Отмена» справа."""
    return ui.row((words.RESTART, do(key + YES), "danger") if danger else (words.RESTART, do(key + YES)), _cancel())


def zones() -> str:
    """Ряды выбора пояса: сдвиги одним касанием, пояс сервера, свой ввод, отмена."""
    return (ui.row(*((word.removeprefix("UTC"), terms.choice(SEC, TIMEZONE, word)) for word in OFFSETS))
            + ui.row((words.LIKE_SERVER, terms.choice(SEC, TIMEZONE, terms.NONE)),
                     (words.OTHER, SetCB(sec=SEC, act="edit", key=TIMEZONE.key)))
            + ui.row(_cancel()))


__all__ = ["ARROWS", "AWG", "BOT", "LINK_KEYS", "OFFSETS", "SEC", "YES", "ask", "do", "link_keys", "restarts",
           "running", "start", "zones"]
