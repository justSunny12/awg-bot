"""edit.py — слова правки условий профиля слоями над карточкой: имя, лимит устройств, лимит трафика — выбор и своё число;
всплывашки пресетов. Имена экранируются здесь."""
from __future__ import annotations

from typing import Final

from awgbot.render.clock import INFINITY
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.units import volume

_NAME: Final = "✏️ <b>Имя профиля</b>"
_DEVICES: Final = "<b>Лимит устройств</b>"
_TRAFFIC: Final = "<b>Лимит трафика</b>"


def name(now: str) -> tuple[str, ...]:
    return rich.para(f"{_NAME} · сейчас {_e(now)}"), rich.para("Пришли новое имя")


def _devices(limit: int) -> str:
    return str(limit) if limit else INFINITY


def _traffic(limit: int) -> str:
    return volume(limit) if limit else INFINITY


def devices_pick(limit: int, used: int) -> str:
    return rich.para(f"📱 {_DEVICES} · сейчас {_devices(limit)}, занято {used}")


def devices_number(limit: int) -> tuple[str, ...]:
    return rich.para(f"✏️ {_DEVICES} · сейчас {_devices(limit)}"), rich.para("Пришли число; 0 — без лимита")


def devices_toast(old: int, new: int) -> str:
    return f"Лимит устройств: {_devices(old)} → {_devices(new)}"


def traffic_pick(limit: int) -> str:
    return rich.para(f"📊 {_TRAFFIC} · сейчас {_traffic(limit)} в месяц")


def traffic_number(limit: int) -> tuple[str, ...]:
    return rich.para(f"✏️ {_TRAFFIC} · сейчас {_traffic(limit)} в месяц"), rich.para("Пришли число ГБ; 0 — без лимита")


def traffic_toast(old: int, new: int) -> str:
    return f"Лимит трафика: {_traffic(old)} → {_traffic(new)} в месяц"


__all__ = ["devices_number", "devices_pick", "devices_toast", "name", "traffic_number", "traffic_pick", "traffic_toast"]
