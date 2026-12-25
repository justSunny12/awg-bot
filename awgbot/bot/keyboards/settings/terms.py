"""terms.py — кнопки, общие экранам настроек: дверь раздела, тумблер, вводимое значение, шаги пути.

Кнопка тумблера несёт положение, которого хотят, а не «переключить»: второе касание того же слова не возвращает как было.
У кнопок прежних выпусков положения нет — они устаревшие.
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.settings.model import Setting
from awgbot.bot import ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.middleware import ADMIN
from awgbot.render import toggle
from awgbot.render.settings import terms as words
from awgbot.render.textfmt.fit import Step

# разделы в данных кнопок
ROOT: Final = "root"
NOTIFY: Final = "notify"
EVENTS: Final = "ncl"
SERVER: Final = "srv"
RESOLVER: Final = "dns"
MOVE: Final = "mig_prep"
SSH: Final = "fw"
MAIL: Final = "email"
SUBS: Final = "subs"
BACKUPS: Final = "backup"
MONITOR: Final = "mon"
SERVICE: Final = "svc"
UPDATES: Final = "upd"
GATEWAYS: Final = "rt"

ON: Final = "on"
OFF: Final = "off"


def kind(sec: str) -> str:
    """Вид реестра экранов: тем же именем раздел называют кнопки «Отмена» прежних сообщений."""
    return f"set_{sec}"


def door(sec: str, label: str) -> str:
    return ui.word(label, SetCB(sec=sec))


def switch(sec: str, s: Setting[bool], on: bool) -> str:
    """Значение строки тумблера: положение и глагол, который его меняет."""
    return toggle.state(on, ui.word(toggle.TURN_OFF if on else toggle.TURN_ON,
                                    SetCB(sec=sec, act="toggle", key=s.key, val=OFF if on else ON)))


def value(sec: str, s: Setting[Any], shown: str) -> str:
    """Вводимое значение — ссылкой на свой ввод; `shown` — простой текст."""
    return ui.word(shown, SetCB(sec=sec, act="edit", key=s.key))


def path(*above: tuple[str, str]) -> tuple[Step, ...]:
    """Путь до экрана раздела: «Настройки» и разделы над ним — (раздел, его подпись)."""
    return *steps(ADMIN, "settings"), *(Step(words.step(label), SetCB(sec=sec).pack()) for sec, label in above)


__all__ = ["BACKUPS", "EVENTS", "GATEWAYS", "MAIL", "MONITOR", "MOVE", "NOTIFY", "OFF", "ON", "RESOLVER", "ROOT", "SERVER",
           "SERVICE", "SSH", "SUBS", "UPDATES", "door", "kind", "path", "switch", "value"]
