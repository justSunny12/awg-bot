"""limit.py — слова предела трафика устройства, общие у правки своего устройства и у нового устройства другу: экран
пресетов, приглашение к своему числу, переспросы и итог смены.

Свой предел устройства 0 — нет своего: устройство живёт в пределе профиля, если он есть («как у профиля»), иначе без
предела («∞»). Объёмы — `units.volume`, имена экранируются здесь.
"""
from __future__ import annotations

from html import escape
from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.units import volume

AS_PROFILE: Final = "как у профиля"
UNLIMITED: Final = "∞"
BAD_NUMBER: Final = "Нужно целое число ГБ"
_HEAD: Final = "📊 <b>Лимит трафика</b>"


def _of(name: str) -> str:
    return f"{_HEAD} устройства «{escape(name)}»"


def screen(name: str, limit: int, profile_limit: int) -> str:
    """«📊 Лимит трафика устройства «Телефон» · сейчас как у профиля · не больше 50 ГБ»."""
    cap = f" · не больше {volume(profile_limit)}{' профиля' if limit else ''}" if profile_limit else ""
    return f"{_of(name)} · сейчас {_now(limit, profile_limit)}{cap}"


def new_screen(name: str, profile_limit: int) -> str:
    """Предел ещё не заведённого устройства другу: «… устройства «Телефон мамы» · не больше 50 ГБ профиля»."""
    return _of(name) + (f" · не больше {volume(profile_limit)} профиля" if profile_limit else "")


def _number(profile_limit: int) -> tuple[str, str]:
    cap = f" · не больше {volume(profile_limit)} (лимит профиля)" if profile_limit else ""
    return f"✏️ <b>Лимит трафика</b>{cap}", f"Пришли число ГБ; 0 — {AS_PROFILE if profile_limit else 'без лимита'}"


def prompt(profile_limit: int) -> str:
    """Приглашение прислать своё число ГБ; 0 — без своего предела."""
    return "\n\n".join(_number(profile_limit))


def _now(limit: int, profile_limit: int) -> str:
    return volume(limit) if limit else AS_PROFILE if profile_limit else UNLIMITED


def pick(limit: int, profile_limit: int) -> str:
    """Слой выбора: «📊 Лимит трафика · сейчас как у профиля, не больше 50 ГБ»."""
    cap = f", не больше {volume(profile_limit)}" if profile_limit else ""
    return rich.para(f"{_HEAD} · сейчас {_now(limit, profile_limit)}{cap}")


def number(profile_limit: int) -> tuple[str, ...]:
    """Слой ввода своего числа ГБ; 0 — без своего предела."""
    return tuple(map(rich.para, _number(profile_limit)))


def changed_toast(old: int, new: int, profile_limit: int) -> str:
    """Всплывашкой: «Лимит трафика: как у профиля → 10 ГБ»."""
    return f"Лимит трафика: {_now(old, profile_limit)} → {_now(new, profile_limit)}"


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


__all__ = ["AS_PROFILE", "BAD_NUMBER", "UNLIMITED", "admin_prompt", "changed", "changed_toast", "new_screen", "number",
           "pick", "prompt", "screen"]
