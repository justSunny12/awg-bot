"""join.py — слова выбора устройства для шлюза: какое станет новым или резервным шлюзом, чем заменить устройство шлюза,
и вопросы перед выдачей команды (это устройство, новое вместо прежнего, то же заново).

Режим — откуда пришли: шлюзов ещё нет — первый, есть — резервный, со слотом — замена. У замены каждая страница говорит,
что будет с трафиком: заменяемый несёт его — уйдёт на резерв, нет — пользователей не затронет. Перенос настроек
SSH-доступа спрашивается только у замены другим устройством и только когда копия есть. Имена устройств и шлюзов — от
человека: всё экранируется здесь.
"""
from __future__ import annotations

from typing import Final, Literal

from awgbot.render.gateways.terms import REPLACE
from awgbot.render.textfmt import rich
from awgbot.render.words import esc, esc_q

Mode = Literal["new", "standby", "replace"]

# шаг пути — последний, по режиму
STEP: Final[dict[str, str]] = {"new": "Подключение", "standby": "Резерв", "replace": "Замена"}
NEW_DEVICE: Final = "➕ Новое устройство"
SAME: Final = "🔁 Это же заново"
CONNECT: Final = "🛰 Подключить"
AGAIN: Final = "🔁 Подключить заново"
NONE: Final = "Подходящих своих устройств нет"
NOTE: Final = ("До ввода кода замену можно отменить — линк вернётся прежнему устройству; через час без подключения она "
               "отменится сама")
# всплывашки
NOT_FOUND: Final = "Устройство не найдено"
PREPARING: Final = "Команда уже готовится — придёт следующим сообщением"
NOT_DEPLOYED: Final = "РФ-доступ не развёрнут — сначала разверни его"
# почему ещё один шлюз не завести (`slots.can_add`); «max» называет потолок сам
CANT_ADD: Final[dict[str, str]] = {
    "not_setup": NOT_DEPLOYED,
    "no_port": "В настройках нет порта для линка ещё одного шлюза",
    "no_cidr": "В настройках нет подсети для линка ещё одного шлюза",
}
# перенос настроек SSH-доступа на новое устройство — строка вопроса и подпись её подсветки
KEEP: Final = "🛡 Настройки SSH-доступа"
CARRY: Final = "перенести"
DROP: Final = "не переносить"
SUPERSEDES: Final = "Прежняя команда подключения этого шлюза перестанет действовать"


def full(most: int) -> str:
    return f"Шлюзов уже {most} — больше не подключить: чтобы добавить другой, убери один"


def device(name: str) -> str:
    """Строка устройства в списке — подпись слова-кнопки (простой текст)."""
    return f"📱 {name}"


def address(addr: str) -> str:
    return f"<code>{esc(addr)}</code>"


def _role(gw: str, active: bool) -> str:
    return f"{gw} сейчас активный: трафик уйдёт на резерв, если он жив" if active else \
        "Шлюз резервный: трафик пользователей не затронут"


def head(mode: Mode, gw: str = "") -> str:
    """Заголовок выбора; `gw` — заменяемый шлюз (простой текст)."""
    if mode == "replace":
        return rich.para(f"🔁 <b>Чем заменить {esc(gw)}?</b>")
    what = "резервным шлюзом" if mode == "standby" else "шлюзом"
    return rich.para(f"🛰 <b>Какое устройство станет {what}?</b>")


def lead(mode: Mode, gw: str = "", active: bool = False) -> str:
    if mode == "new":
        return rich.para("Выбери своё устройство или создай новое — пришлю команду, которую надо выполнить на нём")
    if mode == "standby":
        return rich.para("Перестанет отвечать активный шлюз — РФ-доступ пойдёт через резервный. Пришлю команду, которую "
                         "надо выполнить на устройстве")
    return rich.para("Линк сразу перейдёт на ключи новой команды, прежнее устройство отключится. "
                     + _role(esc(gw), active))


def note() -> str:
    return rich.quote(NOTE, more=True)


def keep(chosen: str) -> str:
    """Строка переноса настроек: `chosen` — значение с отметкой выбранного и словом-кнопкой другого (HTML)."""
    return rich.facts([(KEEP, chosen)])


def carry(on: bool, other: str) -> str:
    """Значение строки переноса: выбранное — с отметкой, `other` — слово-кнопка другого положения."""
    return f"✅ {CARRY} · {other}" if on else f"{other} · ✅ {DROP}"


def _tail(keep_row: str, supersedes: bool) -> tuple[str, ...]:
    return tuple(b for b in (keep_row, rich.para(f"⚠️ {SUPERSEDES}") if supersedes else "") if b)


def device_ask(mode: Mode, dev: str, gw: str = "", active: bool = False, keep_row: str = "",
               supersedes: bool = False) -> tuple[str, ...]:
    """Вопрос «это устройство станет шлюзом?»; `dev`, `gw` — простой текст, `keep_row` — строка переноса (HTML)."""
    instead = f" вместо {esc(gw)}" if mode == "replace" else ""
    out = [rich.para(f"🛰 <b>Сделать «{esc_q(dev)}» шлюзом{instead}?</b>"),
           rich.para("Оно перестанет считаться в лимите устройств; удалить, заблокировать и выдать ссылку будет нельзя")]
    if mode == "replace":
        out.append(rich.para(f"{esc(gw)} отключится сразу. {_role(esc(gw), active)}"))
    elif mode == "standby":
        out.append(rich.para("Станет резервным: трафик пойдёт через него, только если активный не отвечает"))
    return (*out, *_tail(keep_row, supersedes))


def fresh_ask(gw: str, name: str | None, active: bool, keep_row: str = "", supersedes: bool = False) -> tuple[str, ...]:
    """Вопрос «заменить новым устройством?»; `name` — имя, с которым устройство заведётся (`None` — не узнать)."""
    made = f"устройство «{esc_q(name)}»" if name else "новое устройство"
    return (rich.para(f"🔁 <b>Заменить {esc(gw)} новым устройством?</b>"),
            rich.para(f"Создам в твоём профиле {made} и пришлю команду для него. {esc(gw)} отключится сразу"),
            rich.para(_role(esc(gw), active)), *_tail(keep_row, supersedes))


def same_ask(gw: str, active: bool, supersedes: bool = False) -> tuple[str, ...]:
    return (rich.para(f"🔁 <b>Подключить {esc(gw)} заново?</b>"),
            rich.para("Пришлю новую команду для этого же устройства; линк сразу перейдёт на её ключи и простоит, пока "
                      "шлюз не подключится. Настройки шлюза вернутся сами"),
            rich.para(_role(esc(gw), active)), *_tail("", supersedes))


__all__ = ["AGAIN", "CANT_ADD", "CARRY", "CONNECT", "DROP", "KEEP", "Mode", "NEW_DEVICE", "NONE", "NOTE", "NOT_DEPLOYED",
           "NOT_FOUND", "PREPARING", "REPLACE", "SAME", "STEP", "SUPERSEDES", "address", "carry",
           "device", "device_ask", "fresh_ask", "full", "head", "keep", "lead", "note", "same_ask"]
