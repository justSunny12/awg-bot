"""
textfmt/ — чистые помощники форматирования текста: экранирование, объёмы,
склонения, ссылки на экраны и людей, шапка экрана и атомы итога.

Без aiogram и без слоя бота: ими пользуются и тексты бота (bot/texts,
bot/ui ре-экспортируют их под прежними именами), и тексты уведомлений домена
(domain/notices) — домен не тянет bot.texts. Прежний путь `awgbot.util.textfmt`
отдаёт эти же объекты и сверх них — три помощника, которым нужны настройки
установки и модули агента (ссылка на профиль, строка доступа, значок устройства).

Части: base — экранирование, ссылки на экраны, дерево вложенных строк,
объёмы, ссылка на человека, склонения; atoms — сборщик экрана и
атомы текста (шапка, статус, тумблер, подтверждение, итог, всплывашка,
обрезка с «…»); tail —
хвост обрезанного списка (ссылкой на экран со всем списком или «[+N]»); rich — блоки богатого сообщения строкой HTML
(берётся модулем: `from awgbot.render.textfmt import rich`); fit — что помещается в строку на телефоне: ряд кнопок и путь.
"""
from __future__ import annotations

from awgbot.render.units import _BYTES_PER_GB, _BYTES_PER_TB, _num, amount, plural_ru, unit_for, volume

from .base import (
    deep_link, admin_device_link, _SUB, tree, sub_line, _e,
    gb, used_of_limit, MONTHS_RU, month_name,
    rf_value, updown_brief, _limit_devices_str, details,
    plain_ip, tg_link, _n_devices, num, more, unlimited)
from .tail import more_link, more_count
from .atoms import (
    STATUS, TOAST_MAX, TEXT_MAX, _TAG, st, tick, head, prompt, label, sub, screen, confirm,
    fail, result, changed, Toast, _u16, toast, clip)

__all__ = [
    "deep_link", "admin_device_link", "_SUB", "tree", "sub_line",
    "_e", "_num", "gb", "_BYTES_PER_TB", "unit_for", "amount", "volume",
    "used_of_limit", "MONTHS_RU", "month_name", "rf_value", "updown_brief", "_BYTES_PER_GB",
    "_limit_devices_str", "details", "plain_ip", "tg_link", "_n_devices",
    "num", "more", "more_link", "more_count", "unlimited", "plural_ru",
    "STATUS", "TOAST_MAX", "TEXT_MAX", "_TAG", "st", "tick", "head", "prompt", "label", "sub",
    "screen", "confirm", "fail", "result", "changed", "Toast", "_u16", "toast", "clip"]
