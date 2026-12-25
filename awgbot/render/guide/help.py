"""help.py — экран «❓ Как подключить»: выбор платформы. Кнопки платформ — слова главной пользователя
(`render/panel/client`): тот же выбор стоит и на приветствии после активации."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.bar import name
from awgbot.render.panel.client import HELP
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

ASK: Final = "❓ <b>Как подключить</b> — какое у тебя устройство?"


def page(home: Sequence[Step], platforms: str) -> str:
    """Экран под главной: путь, вопрос и ряды платформ."""
    return rich.path(*home, Step(name(HELP))) + rich.para(ASK) + platforms


__all__ = ["ASK", "page"]
