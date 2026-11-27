"""telegram.py — шаблоны событий пула адресов Telegram (`channels.telegram`): анонсы сетей Telegram не обновляются,
снова обновляются, сеть пула больше не анонсируется страницей Bot API. Пояс показа — у события (`Shown.tz`)."""
from __future__ import annotations

from datetime import tzinfo
from typing import Any

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.moment import parse_iso
from awgbot.render.words import esc, text


@template(ev.evt_channel_pool_core_lost)
def _pool_core_lost(s: Shown) -> str:
    return (f"⚠️ Сеть <code>{esc(text(s, 'prefix'))}</code> со страницы Bot API больше не анонсирует Telegram — "
            "пул её держит, но страница могла устареть")


@template(ev.evt_channel_pool_ok)
def _pool_ok(s: Shown) -> str:
    return "🟢 Анонсы сетей Telegram снова обновляются"


@template(ev.evt_channel_pool_stale)
def _pool_stale(s: Shown) -> str:
    at = _date(text(s, "since"), tz=s.tz)
    return ("⚠️ Анонсы сетей Telegram не обновлялись" + (f" с {at}" if at else "")
            + ": источник не отвечает — пул адресов для управления ботом прежний")


def _date(iso: Any, *, tz: tzinfo) -> str:
    try:
        return parse_iso(iso, tz).strftime("%d.%m")
    except (ValueError, TypeError):
        return ""
