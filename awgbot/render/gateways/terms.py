"""terms.py — слова, общие экранам шлюзов: как шлюз назван, глаголы строк, что сказать, когда ответа шлюза нет, что не
принято из введённого списком."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render import chat
from awgbot.render.textfmt import rich
from awgbot.render.timeutil.fmt import age_short

HERE: Final = "Шлюзы"                       # корень раздела — шаг пути
SETUP: Final = "⚙️ Настройки шлюза"
SETUP_STEP: Final = "Настройки"             # она же шагом пути: чьи — сказано шагом раньше
HEALTH: Final = "🩺 Здоровье"
SSH: Final = "🛡 SSH-доступ"
VPN: Final = "🔀 VPN за шлюзом"
ROUTER: Final = "🛜 Настройка роутера"
NETS: Final = "🗺 Подсети"
SWITCH: Final = "переключить"
EDIT: Final = "изменить"
SET_UP: Final = "настроить"
OPEN: Final = "открыть"
REMOVE: Final = "убрать"
TURN_ON: Final = "включить"
TURN_OFF: Final = "выключить"
LISTS: Final = "📋 Списки"
REFRESH: Final = "🔄"
REPAIR: Final = "🚑 Восстановить"
REPLACE: Final = "🔁 Заменить"
NEVER: Final = "ещё не обновлялись"         # общие списки
SMB: Final = "🗂 SMB"
CHECK_PATH: Final = "🔎 Проверить путь"
# показания шлюза спрашиваются в момент показа; связи нет — так и сказано, а не «всё хорошо»
NO_LINK: Final = "нет связи со шлюзом"
APPLYING: Final = "шлюз сейчас применяет настройки"
OTHER_LINE: Final = f"⚠️ {chat.GATEWAY_LINE}"   # шлюз другой линии выпусков: экран говорит только это, действий нет
# VPN за шлюзом без подсетей некуда пускать: и «включить» экрана, и отказ включения
NETS_FIRST: Final = "Сначала задай подсети в настройках шлюза"
NOT_ADDED: Final = "Не добавлено:"
NOT_TAKEN: Final = "Не принято:"
SHOWN: Final = 5                            # не принятого поимённо; прочее — дверью в список
# шлюз по замерам — те же слова в «Шлюзах» и на главной администратора
ACTIVE: Final = "активен"
STANDBY: Final = "резерв"
CHECKING: Final = "проверка связи"


def name(slot: int, name: str, label: str = "") -> str:
    """Шлюз на экране (простой текст): имя устройства, за ним подпись места; имени нет — «шлюз N»."""
    shown = name or f"шлюз {slot}"
    return f"{shown} ({label})" if label else shown


def ping(ms: int | None) -> str:
    """Ответ шлюза хвостом строки: « · 12 мс»; не измерен — пусто."""
    return "" if ms is None else f" · {ms} мс"


def silent(bad_for: int) -> str:
    """«не отвечает 3 ч»: сколько длится недоступность; только началась — без срока."""
    return "не отвечает" + (f" {age_short(bad_for)}" if bad_for else "")


def step(title: str) -> str:
    """Имя экрана без значка — шаг пути."""
    return title.split(" ", 1)[-1]


def rest(n: int) -> str:
    """Подпись двери в список не принятого: «и ещё 7»."""
    return f"и ещё {n - SHOWN}"


def rejected(rows: Sequence[str], more: str) -> str:
    """Не принятое (строки — готовый HTML «`запись` — причина») под словами отказа; прочее — `more`, слово-дверь в
    список, а нет её — счётом."""
    lines = [f"• {one}" for one in rows[:SHOWN]]
    if len(rows) > SHOWN:
        lines.append(f"• {more or rest(len(rows))}")
    return rich.para(*lines)


__all__ = ["ACTIVE", "APPLYING", "CHECKING", "CHECK_PATH", "EDIT", "HEALTH", "HERE", "LISTS", "NETS", "NETS_FIRST", "NEVER", "NOT_ADDED",
           "NOT_TAKEN", "NO_LINK", "OPEN", "OTHER_LINE", "REFRESH", "REMOVE", "REPAIR", "REPLACE", "ROUTER", "SETUP",
           "SETUP_STEP", "SET_UP", "SHOWN", "SMB", "SSH", "STANDBY", "SWITCH", "TURN_OFF", "TURN_ON", "VPN", "name",
           "ping", "rejected", "rest", "silent", "step"]
