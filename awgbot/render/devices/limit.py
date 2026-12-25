"""limit.py — слова предела трафика устройства слоями: выбор и своё число (оно же у нового устройства другу; у
администратора — с тем, что сейчас), переспрос и итог смены.

Свой предел устройства 0 — нет своего: устройство живёт в пределе профиля, если он есть («как у профиля»), иначе без
предела («∞»). Объёмы — `units.volume`.
"""
from __future__ import annotations

from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.units import volume

AS_PROFILE: Final = "как у профиля"
UNLIMITED: Final = "∞"
BAD_NUMBER: Final = "Нужно целое число ГБ"


def _now(limit: int, profile_limit: int) -> str:
    return volume(limit) if limit else AS_PROFILE if profile_limit else UNLIMITED


def _said(limit: int, profile_limit: int) -> str:
    cap = f", не больше {volume(profile_limit)}" if profile_limit else ""
    return f"<b>Лимит трафика</b> · сейчас {_now(limit, profile_limit)}{cap}"


def pick(limit: int, profile_limit: int) -> str:
    """Слой выбора: «📊 Лимит трафика · сейчас как у профиля, не больше 50 ГБ»."""
    return rich.para(f"📊 {_said(limit, profile_limit)}")


def _send(profile_limit: int) -> str:
    return rich.para(f"Пришли число ГБ; 0 — {AS_PROFILE if profile_limit else 'без лимита'}")


def number(profile_limit: int) -> tuple[str, ...]:
    """Слой ввода своего числа ГБ; 0 — без своего предела."""
    cap = f" · не больше {volume(profile_limit)} (лимит профиля)" if profile_limit else ""
    return rich.para(f"✏️ <b>Лимит трафика</b>{cap}"), _send(profile_limit)


def number_now(limit: int, profile_limit: int) -> tuple[str, ...]:
    """То же у администратора: и что сейчас."""
    return rich.para(f"✏️ {_said(limit, profile_limit)}"), _send(profile_limit)


def changed_toast(old: int, new: int, profile_limit: int) -> str:
    """Всплывашкой: «Лимит трафика: как у профиля → 10 ГБ»."""
    return f"Лимит трафика: {_now(old, profile_limit)} → {_now(new, profile_limit)}"


__all__ = ["AS_PROFILE", "BAD_NUMBER", "UNLIMITED", "changed_toast", "number", "number_now", "pick"]
