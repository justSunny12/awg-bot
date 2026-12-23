"""online.py — слова «📶 Онлайн»: шапка со счётом, запись шлюза и устройства, строка «обновлено … 🔄».

Счёт — как на главной (`units.online_value`): профилей среди устройств на связи может не быть (только устройства без
профиля) — тогда одни устройства, нули не выводим.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render import links
from awgbot.render import moment as _m
from awgbot.render.clock import Clock
from awgbot.render.device_label import GATEWAY, GATEWAY_TAG
from awgbot.render.screen import head
from awgbot.render.textfmt.base import deep_link, plain_ip
from awgbot.render.units import online_value

TITLE: Final = "📶 Онлайн"
EMPTY: Final = "Сейчас никто не подключён"
NOBODY: Final = "без профиля"


def header(profiles: int, devices: int, label: str) -> str:
    """«📶 Онлайн: 2 профиля, 2 устройства · стр. 1 из 3»; никого — «📶 Онлайн: 0»."""
    return head(TITLE, meta=[label], value=online_value(profiles, devices))


def gateway(name: str, address: str) -> str:
    """«🛰 NASPi [шлюз] · 10.8.1.7»; `name` — готовая разметка."""
    return f"{GATEWAY} {name} {GATEWAY_TAG} · {plain_ip(address)}"


def device(name: str, who: str, address: str) -> str:
    """«🟢 iPhone · Ксюша · 10.8.1.2»; `name`, `who` — готовая разметка, без профиля — `NOBODY`."""
    return f"🟢 {name} · {who} · {plain_ip(address)}"


def refreshed(clock: Clock, username: str, at: Moment | None) -> str:
    """«<i>обновлено 15.09 12:00:00 (UTC+5) 🔄</i>» — момент замера ссылкой на этот же экран; замера нет — «сейчас»."""
    when = clock.now if at is None else _m.parse_iso(at, clock.tz)
    stamp = f"{_m.fmt_date_ui(when, clock.tz, clock.now)} {_m.fmt_clock_ui(when, clock.tz, seconds=True)}"
    return f"<i>обновлено {deep_link(username, links.ONLINE, stamp + ' 🔄')}</i>"


__all__ = ["EMPTY", "NOBODY", "TITLE", "device", "gateway", "header", "refreshed"]
