"""edit.py — слова экрана «✏️ Изменить» профиля и его диалогов: имя, лимит устройств, лимит трафика; подписи
кнопок экрана.

Строки собираются из простых значений ответов агента: имя профиля, начало и конец периода как записаны (у
бессрочной подписки и открытой приостановки конца нет), предел мест, предел трафика профиля в байтах, занятые
места. Год в датах — только не текущий (часы показа).
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e, _limit_devices_str, _n_devices, gb
from awgbot.render.units import volume

EDIT_NAME: Final = "✏️ Имя"
EDIT_PERIOD: Final = "✏️ Период"
EDIT_DEVICES: Final = "✏️ Устройства"
EDIT_TRAFFIC: Final = "✏️ Трафик"
DELETE: Final = "🗑 Удалить профиль"

NUMBER_BAD_LIMIT: Final = "⚠️ Лимит — целое число (0 — без лимита), попробуй ещё раз"
NUMBER_BAD_TRAFFIC: Final = "⚠️ Лимит — целое число ГБ (0 — без лимита), попробуй ещё раз"
NAME_EMPTY: Final = "⚠️ Имя пустое — пришли ещё раз"


def name_long(most: int) -> str:
    """Имя длиннее, чем принимает профиль, — переспрос: обрезать молча значило бы назвать профиль не тем именем,
    которое прислали."""
    return f"⚠️ Имя длиннее {most} знаков — пришли короче"


def edit_text(clock: Clock, name: str, *, start: Moment | None, end: Moment | None, device_limit: int,
              traffic_limit: int) -> str:
    """«✏️ Ксюша — изменить» и строка текущих значений: период, места, трафик в месяц."""
    if end is not None:
        # год — только не текущий: «15.09 → 15.10.27» (как в карточке «с 15.09»)
        period = (f"Период: {clock.date(start)} → {clock.date(end)}" if start is not None
                  else f"Период: до {clock.date(end)}")
    else:
        period = "Период: бессрочно"
    devs = _n_devices(device_limit) if device_limit else "∞ устройств"
    traffic = f"{volume(traffic_limit)} в месяц" if traffic_limit else "∞ ГБ в месяц"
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


def devs_limit_note(old: int, new: int, used: int) -> str:
    """Итог первой строкой; занято больше нового предела — сразу сказать, что новое устройство не добавить."""
    note = f"✅ Лимит устройств: {_limit_devices_str(old)} → {_limit_devices_str(new)}"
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


def traffic_limit_note(old: int, new: int) -> str:
    """«✅ Лимит трафика: 50 → 70 ГБ в месяц» — единица одна, у «∞» её нет."""
    def _f(b: int) -> str:
        return gb(b) if b else "∞"
    tail = " ГБ в месяц" if new else " в месяц"
    return f"✅ Лимит трафика: {_f(old)} → {_f(new)}{tail}"


__all__ = ["DELETE", "EDIT_DEVICES", "EDIT_NAME", "EDIT_PERIOD", "EDIT_TRAFFIC", "NAME_EMPTY", "NUMBER_BAD_LIMIT",
           "NUMBER_BAD_TRAFFIC", "devs_limit_note", "devs_limit_other_prompt", "devs_limit_prompt", "edit_text",
           "name_long", "name_note", "name_prompt", "traffic_limit_note", "traffic_limit_other_prompt",
           "traffic_limit_prompt"]
