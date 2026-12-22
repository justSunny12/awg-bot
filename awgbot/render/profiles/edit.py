"""edit.py — слова экрана «✏️ Изменить» профиля и его диалогов: имя, лимит устройств, лимит трафика; подписи
кнопок экрана.

Строки собираются из простых значений ответов агента: имя профиля, начало периода как записано и конец, каким его
показывает карточка (у бессрочной подписки конца нет), предел мест, предел трафика профиля в байтах, занятые
места. Переспросы имени и чисел — `terms`, общие с мастером нового профиля. Год в датах — только не текущий (часы
показа). Итог лимита с `who` (готовая ссылка на профиль) — для главной: там не видно, о каком профиле речь.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.screen import head
from awgbot.render.profiles import terms
from awgbot.render.textfmt.base import _e, _limit_devices_str, gb
from awgbot.render.units import traffic_month, volume

EDIT_NAME: Final = "✏️ Имя"
EDIT_DEVICES: Final = "✏️ Устройства"
EDIT_TRAFFIC: Final = "✏️ Трафик"
DELETE: Final = "🗑 Удалить профиль"


def edit_text(clock: Clock, name: str, *, start: Moment | None, end: Moment | None, device_limit: int,
              traffic_limit: int) -> str:
    """«✏️ Ксюша — изменить» и строка текущих значений: период, места, трафик в месяц."""
    if end is not None:
        # год — только не текущий: «15.09 → 15.10.27» (как в карточке «с 15.09»)
        period = (f"Период: {clock.date(start)} → {clock.date(end)}" if start is not None
                  else f"Период: до {clock.date(end)}")
    else:
        period = "Период: бессрочно"
    devs = terms.devices(device_limit)
    traffic = traffic_month(traffic_limit)
    return f"{head(f'✏️ {_e(name)}')} — изменить\n{period} · {devs} · {traffic}"


def name_prompt(name: str) -> str:
    return head("✏️ Имя профиля", meta=[f"сейчас {_e(name)}"]) + "\n\nПришли новое имя"


def name_note(old: str, new: str) -> str:
    return f"✅ Имя профиля: {_e(old)} → {_e(new)}"


def devs_limit_prompt(name: str, limit: int, used: int) -> str:
    cur = _limit_devices_str(limit)
    return head(f"📱 Лимит устройств профиля {_e(name)}", meta=[f"сейчас {cur}, занято {used}"])


def devs_limit_other_prompt(name: str, limit: int) -> str:
    """«✏️ Другое» у лимита устройств: тот же заголовок, пустая строка, что прислать."""
    return (head(f"✏️ Лимит устройств профиля {_e(name)}", meta=[f"сейчас {_limit_devices_str(limit)}"])
            + "\n\nПришли число; 0 — без лимита")


def _what(label: str, who: str) -> str:
    """«✅ Лимит устройств:» на экране правки; с `who` — «✅ <профиль>: лимит устройств»."""
    return f"✅ {who}: {label.lower()}" if who else f"✅ {label}:"


def devs_limit_note(old: int, new: int, used: int, who: str = "") -> str:
    """Итог первой строкой; занято больше нового предела — сразу сказать, что новое устройство не добавить."""
    note = f"{_what('Лимит устройств', who)} {_limit_devices_str(old)} → {_limit_devices_str(new)}"
    if new and used > new:
        note += f" · ⚠️ занято {used} — на {used - new} больше лимита, новое не добавить"
    return note


def _traffic_cur(limit: int) -> str:
    return volume(limit) if limit else "∞"


def traffic_limit_prompt(name: str, limit: int) -> str:
    return head(f"📊 Лимит трафика профиля {_e(name)}", meta=[f"сейчас {_traffic_cur(limit)} в месяц"])


def traffic_limit_other_prompt(name: str, limit: int) -> str:
    """«✏️ Другое» у лимита трафика профиля."""
    return (head(f"✏️ Лимит трафика профиля {_e(name)}", meta=[f"сейчас {_traffic_cur(limit)} в месяц"])
            + "\n\nПришли число ГБ; 0 — без лимита")


def traffic_limit_note(old: int, new: int, who: str = "") -> str:
    """«✅ Лимит трафика: 50 → 70 ГБ в месяц» — единица одна, у «∞» её нет."""
    def _f(b: int) -> str:
        return gb(b) if b else "∞"
    tail = " ГБ в месяц" if new else " в месяц"
    return f"{_what('Лимит трафика', who)} {_f(old)} → {_f(new)}{tail}"


__all__ = ["DELETE", "EDIT_DEVICES", "EDIT_NAME", "EDIT_TRAFFIC", "devs_limit_note", "devs_limit_other_prompt",
           "devs_limit_prompt", "edit_text", "name_note", "name_prompt", "traffic_limit_note",
           "traffic_limit_other_prompt", "traffic_limit_prompt"]
