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
MIG: Final = "mig"                       # идущий переезд под «Сервисом»: действия и списки
# списки переезда: двери на них — у «Сервиса»
PENDING: Final = "pending"
ORPHANS: Final = "orphans"
# действия переезда: кнопки — у «Сервиса», вопросы и действия — у своего модуля
START: Final = "start"
FINISH: Final = "finish"
CANCEL: Final = "cancel"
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
WANTED: Final = {ON: True, OFF: False}   # положение, которого хочет кнопка
# «💾 Сделать сейчас» раздела «Бэкапы» (`backups.make`): кнопку рисует раздел, нажатие разбирает свой модуль
BACKUP_NOW: Final = "now"
NONE: Final = "none"                     # выбор «без своего значения»: пустое слово кнопка не несёт — без слова она открывает слой


def kind(sec: str) -> str:
    """Вид реестра экранов: тем же именем раздел называют кнопки «Отмена» прежних сообщений."""
    return f"set_{sec}"


def door(sec: str, label: str) -> str:
    return ui.word(label, SetCB(sec=sec))


def _lever(on: bool, data: SetCB) -> str:
    return toggle.state(on, ui.word(toggle.TURN_OFF if on else toggle.TURN_ON, data))


def switch(sec: str, s: Setting[bool], on: bool) -> str:
    """Значение строки тумблера: положение и глагол, который его меняет."""
    return _lever(on, SetCB(sec=sec, act="toggle", key=s.key, val=OFF if on else ON))


def lever(sec: str, key: str, on: bool) -> str:
    """Тумблер того же вида, который пишет не ключ агента, а своё действие раздела (`act="do"`)."""
    return _lever(on, SetCB(sec=sec, act="do", key=key, val=OFF if on else ON))


def value(sec: str, s: Setting[Any], shown: str) -> str:
    """Вводимое значение — ссылкой на свой ввод; `shown` — простой текст."""
    return ui.word(shown, SetCB(sec=sec, act="edit", key=s.key))


def picks(sec: str, s: Setting[Any], shown: str, word: str = "") -> str:
    """Слово-выбор: без `word` открывает слой выбора, с ним — сразу пишет."""
    return ui.word(shown, choice(sec, s, word))


def choice(sec: str, s: Setting[Any], word: str = "") -> SetCB:
    """Данные кнопки выбора — для рядов слоя."""
    return SetCB(sec=sec, act="pick", key=s.key, val=word)


def mig(key: str) -> SetCB:
    """Переезд профилей под «Сервисом»: действие или список по ключу."""
    return SetCB(sec=MIG, act="do", key=key)


def path(*above: tuple[str, str]) -> tuple[Step, ...]:
    """Путь до экрана раздела: «Настройки» и разделы над ним — (раздел, его подпись)."""
    return *steps(ADMIN, "settings"), *(Step(words.step(label), SetCB(sec=sec).pack()) for sec, label in above)


__all__ = ["BACKUPS", "BACKUP_NOW", "CANCEL", "EVENTS", "FINISH", "GATEWAYS", "MAIL", "MIG", "MONITOR", "MOVE", "NONE",
           "NOTIFY", "OFF", "ON", "ORPHANS", "PENDING", "RESOLVER", "ROOT", "SERVER", "SERVICE", "SSH", "START",
           "SUBS", "UPDATES", "WANTED", "choice", "door", "kind", "lever", "mig", "path", "picks", "switch", "value"]
