"""limit.py — слова предела трафика устройства, общие у правки своего устройства и у нового устройства другу: экран
пресетов, приглашение к своему числу, переспросы и итог смены.

Свой предел устройства 0 — нет своего: устройство живёт в пределе профиля, если он есть («как у профиля»), иначе без
предела («∞»). Объёмы — `units.volume`, имена экранируются здесь.
"""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render.units import volume

AS_PROFILE: Final = "как у профиля"
UNLIMITED: Final = "∞"
BAD_NUMBER: Final = "Нужно целое число ГБ"
_HEAD: Final = "📊 <b>Лимит трафика</b>"


def _of(name: str) -> str:
    return f"{_HEAD} устройства «{escape(name)}»"


def screen(name: str, limit: int, profile_limit: int) -> str:
    """«📊 Лимит трафика устройства «Телефон» · сейчас как у профиля · не больше 50 ГБ»."""
    now = volume(limit) if limit else AS_PROFILE if profile_limit else UNLIMITED
    cap = f" · не больше {volume(profile_limit)}{' профиля' if limit else ''}" if profile_limit else ""
    return f"{_of(name)} · сейчас {now}{cap}"


def new_screen(name: str, profile_limit: int) -> str:
    """Предел ещё не заведённого устройства другу: «… устройства «Телефон мамы» · не больше 50 ГБ профиля»."""
    return _of(name) + (f" · не больше {volume(profile_limit)} профиля" if profile_limit else "")


def prompt(profile_limit: int) -> str:
    """Приглашение прислать своё число ГБ; 0 — без своего предела."""
    cap = f" · не больше {volume(profile_limit)} (лимит профиля)" if profile_limit else ""
    zero = AS_PROFILE if profile_limit else "без лимита"
    return f"✏️ <b>Лимит трафика</b>{cap}\n\nПришли число ГБ; 0 — {zero}"


def _value(limit: int, profile_limit: int, *, new: bool) -> str:
    if limit:
        return volume(limit)
    return f"{UNLIMITED} (не более {volume(profile_limit)} — лимит профиля)" if new and profile_limit else UNLIMITED


def changed(old: int, new: int, profile_limit: int) -> str:
    """«✅ Лимит трафика: ∞ → 10 ГБ»; без своего предела при пределе профиля — с ним в скобках."""
    return f"✅ Лимит трафика: {_value(old, profile_limit, new=False)} → {_value(new, profile_limit, new=True)}"


def admin_prompt(name: str, limit: int, profile_limit: int) -> str:
    """Приглашение администратору прислать своё число ГБ: что сейчас и предел профиля, если он есть."""
    now = volume(limit) if limit else UNLIMITED
    tail = (f" · не больше {volume(profile_limit)} (лимит профиля)\n\nПришли число ГБ; 0 — {AS_PROFILE}"
            if profile_limit else "\n\nПришли число ГБ; 0 — без лимита")
    return f"✏️ <b>Лимит трафика</b> устройства «{escape(name)}» · сейчас {now}{tail}"


__all__ = ["AS_PROFILE", "BAD_NUMBER", "UNLIMITED", "admin_prompt", "changed", "new_screen", "prompt", "screen"]
