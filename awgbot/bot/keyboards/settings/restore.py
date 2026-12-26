"""Кнопки вопроса «♻️ Восстановить резервную копию?»: восстановить и отмена несут отпечаток файла, о котором спросили, —
кнопка вопроса о прежнем файле узнаётся по нему. Шлюз плана — дверь на карточку слота."""
from __future__ import annotations

from typing import Any, Final

from awgbot.bot import ui
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.keyboards.settings import terms
from awgbot.render import chat
from awgbot.render.settings import restore as words
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.rich import DATA_MAX

RESTORE: Final = "restore"               # восстановить отложенную копию (`backups.restore`)
DROP: Final = "restore_drop"             # отказаться от неё (`backups.restore_drop`)
# слоты, которых сейчас нет: снятый после копии и тот, что встанет из неё, — без двери
ABSENT: Final = frozenset({"removed", "restored"})


def _cb(key: str, fp: str) -> SetCB:
    """Данные кнопки с отпечатком; не влезает в предел Telegram целиком — его начало: сверяется началом."""
    room = DATA_MAX - len(SetCB(sec=terms.BACKUPS, act="do", key=key).pack().encode())
    return SetCB(sec=terms.BACKUPS, act="do", key=key, val=fp[:max(room, 0)])


def answers(fp: str) -> str:
    """Опасное слева, «Отмена» справа: отмена отбрасывает файл, а не только закрывает вопрос."""
    return ui.row((words.RESTORE, _cb(RESTORE, fp), "danger"), (chat.NO, _cb(DROP, fp)))


def gateway(s: Any, shown: str) -> str:
    """Шлюз плана: есть сейчас — дверь на карточку его слота; нет — имя."""
    if str(s.case) in ABSENT:
        return _e(shown)
    return ui.word(shown, GwSlotCB(action="card", slot=int(s.slot)))


__all__ = ["ABSENT", "DROP", "RESTORE", "answers", "gateway"]
