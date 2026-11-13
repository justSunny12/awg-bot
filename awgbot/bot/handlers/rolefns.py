"""rolefns.py — функции, которые словарь роли (bot/roles) называет строкой «модуль:функция»:
главный экран роли (`main_screen`), экраны ролевых разделов (`role_screens`) и свой текст
корня «⚙️ Настроек» (`root_text`).

Строка словаря — имя, а не путь загрузки: у каждой названной функции здесь свой явный
импорт, чтобы направление импортов читалось разбором, а код не грузился по строке из
данных. Импорт — в момент вызова и атрибутом модуля, как при загрузке по строке:
обработчики ролей сами импортируют разделы (импорт в шапке замкнул бы кольцо), основной
бот не тянет экраны шлюза, пока их не позвали, а подмена функции на её модуле видна
следующему вызову. Имени нет в таблице — `LookupError`: словарь роли назвал функцию,
которой бот не знает (прежде так же падал вызов — на загрузке по строке).
"""
from __future__ import annotations

from typing import Any, Callable, Final


def _admin_main() -> Callable[..., Any]:
    from awgbot.bot.handlers import common
    return common.admin_main_parts


def _gateway_main() -> Callable[..., Any]:
    from awgbot.bot.handlers.gateway import panel
    return panel.panel_main_parts


def _main_sections() -> Callable[..., Any]:
    from awgbot.bot.handlers.settings import render
    return render._screen


def _gateway_sections() -> Callable[..., Any]:
    from awgbot.bot.handlers import gateway
    return gateway._section


def _guest_root_text() -> Callable[..., Any]:
    from awgbot.bot.handlers.settings.reserve import guest
    return guest.settings_root_text


_NAMED: Final[dict[str, Callable[[], Callable[..., Any]]]] = {
    "awgbot.bot.handlers.common:admin_main_parts": _admin_main,
    "awgbot.bot.handlers.gateway.panel:panel_main_parts": _gateway_main,
    "awgbot.bot.handlers.settings.render:_screen": _main_sections,
    "awgbot.bot.handlers.gateway:_section": _gateway_sections,
    "awgbot.bot.handlers.settings.reserve.guest:settings_root_text": _guest_root_text,
}


def role_fn(name: str) -> Callable[..., Any]:
    """Функция, названная словарём роли строкой «модуль:функция» (см. шапку)."""
    load = _NAMED.get(name)
    if load is None:
        raise LookupError(f"словарь роли назвал функцию, которой бот не знает: {name!r}")
    return load()


__all__ = ["role_fn"]
