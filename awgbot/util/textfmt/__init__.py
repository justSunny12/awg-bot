"""Прежний путь пакета форматирования текста — те же объекты, что `awgbot/render/textfmt/`,
не копии; сверх них — ссылка на профиль, строка доступа и значок устройства (они читают
настройки установки и модули агента, `render` их держать не может, — они в `base`).
Части `atoms` и `tail` — те же модули `render`. Уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.render.textfmt import (  # noqa: F401  — прежние имена
    MONTHS_RU, STATUS, TEXT_MAX, TOAST_MAX, Toast, _BYTES_PER_GB, _BYTES_PER_TB, _SUB, _TAG, _days, _days_word, _e,
    _limit_devices_str, _n_devices, _num, _u16, _updown, addr_codes, admin_device_link, amount, changed, clip,
    client_link, confirm, deep_link, details, fail, gb, head, holder_link, holder_name, label, month_name, more,
    more_count, more_line, more_link, note_budget, num, owner_link, owner_name, plain_ip, plural_ru, prompt, result,
    rf_value, screen, st, sub, sub_line, tg_link, tick, toast, tree, unit_for, unlimited, updown_brief,
    used_of_limit, volume)
from . import atoms, tail  # noqa: F401  — части прежнего пути: те же модули render
from .base import access_status_line, device_state, profile_link

__all__ = [
    "deep_link", "profile_link", "admin_device_link", "_SUB", "tree", "sub_line",
    "access_status_line", "_e", "_num", "gb", "_BYTES_PER_TB", "unit_for", "amount", "volume",
    "used_of_limit", "_updown", "MONTHS_RU", "month_name", "rf_value", "updown_brief", "_BYTES_PER_GB",
    "_limit_devices_str", "device_state", "details", "plain_ip", "addr_codes", "tg_link",
    "client_link", "owner_name", "holder_name", "owner_link", "holder_link", "_n_devices",
    "num", "more", "more_link", "more_count", "more_line", "unlimited", "plural_ru", "_days_word", "_days",
    "STATUS", "TOAST_MAX", "TEXT_MAX", "_TAG", "st", "tick", "head", "prompt", "label", "sub",
    "screen", "confirm", "fail", "result", "changed", "Toast", "_u16", "toast", "clip", "note_budget"]
