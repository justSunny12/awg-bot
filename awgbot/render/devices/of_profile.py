"""of_profile.py — слова списка устройств профиля у администратора (когда в карточку профиля они не влезли):
шапка с именем профиля и местами."""
from __future__ import annotations

from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e


def header(name: str, used: int, limit: int) -> str:
    """«📱 Устройства профиля Ксюша · 1 из 3»; без предела мест — просто число."""
    return head(f"📱 Устройства профиля {_e(name)}", meta=[f"{used} из {limit}" if limit else str(used)])


__all__ = ["header"]
