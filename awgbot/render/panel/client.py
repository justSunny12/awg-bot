"""client.py — слова главной пользователя: шапка с именем, строка сервера и доступа через шлюзы, почему
доступа нет, подписка и трафик одной строкой, счётчик устройств; подписи кнопок главной.

Что показать, решает обработчик по ответам агента; здесь — только слова и их склейка тем же текстом, что
видел человек. Имена — экранируются здесь; даты — часами показа (`Clock`) того же события.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from awgbot.proto.types import Moment
from awgbot.render import links
from awgbot.render.clock import Clock
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e, deep_link
from awgbot.render.units import amount, unit_for, volume

RF_NAME: Final = "РФ-доступ"
SUB_PAYLOAD: Final = "sub"               # ссылка строки подписки — экран «💳 Подписка»

# ── подписи кнопок главной (ряд выдачи — `render/issue`) ─────────────────────
DEVICES: Final = "📱 Устройства"
HELD_DEVICES: Final = "📱 Устройства от друзей"
HELD_EMPTY: Final = "Друзья пока не передали тебе устройств"
SUBSCRIPTION: Final = "💳 Подписка"
HELP: Final = "❓ Как подключить"
RF_BUTTON: Final = f"🇷🇺 {RF_NAME}"
# выбор устройства для настройки
HELP_APPLE: Final = "🍎 iPhone / iPad"
HELP_ANDROID: Final = "🤖 Android"
HELP_WINDOWS: Final = "🪟 Windows"
HELP_MAC: Final = "🍏 Mac"
HELP_SKIP: Final = "✅ Настрою сам"

# ── почему доступа нет: строка над подпиской ─────────────────────────────────
TRAFFIC_EXHAUSTED: Final = "⛔ Лимит трафика за месяц исчерпан — доступ приостановлен"
PAUSED: Final = "⏸️ Подписка на паузе — доступ приостановлен"
EXPIRED: Final = "🔴 Подписка истекла — доступ приостановлен"
# статус паузы, которую поставил администратор, — на главной, в «💳 Подписка» и у держателя о владельце
ADMIN_PAUSE_STATUS: Final = "⏸️ на паузе (поставил администратор)"

Rf = Literal["", "off", "down", "up"]    # доступ через шлюзы глазами профиля; пусто — профилю не выдан


@dataclass(frozen=True)
class Owner:
    """Владелец переданного устройства на экране держателя: имя, номер в Telegram и короткое имя."""
    name: str
    tg_id: str
    handle: str


def server_line(ok: bool, rf: Rf) -> str:
    """Строка сервера — про сервер, а не про доступ человека; рядом — доступ через шлюзы, если он выдан."""
    line = "🟢 Сервер доступен" if ok else "🔴 Сервер не отвечает"
    if not rf:
        return line
    label = f"🇷🇺 {RF_NAME}"
    word = {"off": f"{label} выкл", "up": f"{label} 🟢", "down": f"{label} 🔴 недоступен"}[rf]
    return f"{line} · {word}"


def subscription_short(clock: Clock, bot_username: str, *, pause: str | None, pause_until: Moment | None,
                       expired: bool, end: Moment | None, warned: bool) -> str:
    """Строка подписки — вся ссылкой на «💳 Подписка»; `pause` — вид видимой паузы (`user` — своя), `None` — её
    нет. Год — только не текущий."""
    if pause is not None:
        if pause == "user":
            text = f"⏸️ на паузе до {clock.date(pause_until)}" if pause_until else "⏸️ на паузе"
        else:
            text = ADMIN_PAUSE_STATUS
    elif expired:
        text = f"🔴 истекла {clock.date(end)}" if end else "🔴 истекла"
    elif end is None:
        text = "бессрочная"
    elif warned:
        text = f"🟡 истекает {clock.end(end)}"
    else:
        text = f"до {clock.date(end)}"
    return deep_link(bot_username, SUB_PAYLOAD, f"💳 Подписка {text}")


def traffic_short(used: int, limit: int, bonus: int = 0) -> str:
    """«📊 12,3 из 100 ГБ», с добавкой «📊 12,3 из 100(+50) ГБ»; без предела — «📊 12,3 ГБ (безлимит)»."""
    if limit:
        unit, ub = unit_for(used, limit, bonus)
        extra = f"(+{amount(bonus, ub)})" if bonus else ""
        return f"📊 {amount(used, ub)} из {amount(limit, ub)}{extra} {unit}"
    return f"📊 {volume(used)} (безлимит)"


def held_tail(held_n: int, held_owner: str | None, bot_username: str) -> str:
    """Ссылка на список переданных устройств рядом со счётчиком мест профиля."""
    if not held_n:
        return ""
    source = f"от профиля {held_owner}" if held_owner is not None else "от друзей"
    return " " + deep_link(bot_username, links.build(links.HELD), f"(+{held_n} {source})")


def held_row(device: str, owner: str) -> str:
    return f"• {_e(device)} — от профиля {_e(owner)}"


def devices_short(used: int, limit: int, tail: str) -> str:
    """«📱 Устройства: 2 из 3 (+1 от профиля Петя)»; без предела — «📱 Устройства: 2»; пока нет —
    «📱 Устройств пока нет · можно добавить до 3»."""
    if used == 0 and not tail:
        return "📱 Устройств пока нет" + (f" · можно добавить до {limit}" if limit else "")
    return f"📱 Устройства: {used}" + (f" из {limit}" if limit else "") + tail


def main_text(name: str, server: str, access: str, subscription: str, traffic: str, devices: str) -> str:
    """Главная: имя, пустая строка, сервер; почему доступа нет; подписка с трафиком; устройства."""
    lines = [head(f"👋 {_e(name)}"), "", server]
    if access:
        lines.append(access)
    lines.append(f"{subscription} · {traffic}")
    lines.append(devices)
    return "\n".join(lines)


__all__ = ["ADMIN_PAUSE_STATUS", "DEVICES", "EXPIRED", "HELP", "HELP_ANDROID", "HELP_APPLE", "HELP_MAC",
           "HELP_SKIP", "HELP_WINDOWS", "HELD_DEVICES", "HELD_EMPTY", "Owner", "PAUSED", "RF_BUTTON", "RF_NAME", "Rf",
           "SUBSCRIPTION", "SUB_PAYLOAD", "TRAFFIC_EXHAUSTED", "devices_short", "held_row", "held_tail",
           "main_text", "server_line", "subscription_short",
           "traffic_short"]
