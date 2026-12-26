"""terms.py — слова, общие экранам шлюзов: как шлюз назван, глаголы строк, что сказать, когда ответа шлюза нет, что не
принято из введённого списком."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render import chat
from awgbot.render.textfmt import rich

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
NEVER: Final = "ещё не обновлялись"         # общие списки
SMB: Final = "🗂 SMB"
# показания шлюза спрашиваются в момент показа; связи нет — так и сказано, а не «всё хорошо»
NO_LINK: Final = "нет связи со шлюзом"
OTHER_LINE: Final = f"⚠️ {chat.GATEWAY_LINE}"   # шлюз другой линии выпусков: экран говорит только это, действий нет
NOT_ADDED: Final = "Не добавлено:"
NOT_TAKEN: Final = "Не принято:"
SHOWN: Final = 5                            # не принятого поимённо; прочее — дверью в список


def name(slot: int, name: str, label: str = "") -> str:
    """Шлюз на экране (простой текст): имя устройства, за ним подпись места; имени нет — «шлюз N»."""
    shown = name or f"шлюз {slot}"
    return f"{shown} ({label})" if label else shown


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


__all__ = ["EDIT", "HEALTH", "HERE", "NETS", "NOT_ADDED", "NOT_TAKEN", "NO_LINK", "OPEN", "OTHER_LINE", "REMOVE", "ROUTER",
           "NEVER", "SETUP", "SETUP_STEP", "SMB", "TURN_OFF", "TURN_ON", "SET_UP", "SHOWN", "SSH", "SWITCH", "VPN", "name", "rejected", "rest", "step"]
