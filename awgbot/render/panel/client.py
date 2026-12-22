"""client.py — слова главной пользователя: шапка с именем, строка сервера и доступа через шлюзы, подписка и
сразу под ней — почему доступа нет, расход за месяц, счётчик устройств; подписи кнопок главной.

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

# почему доступа нет — от самой сильной причины; истёкшую подписку говорит её же строка
Closed = Literal["", "admin", "traffic", "paused"]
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


def subscription_line(clock: Clock, bot_username: str, *, paused: bool, expired: bool, end: Moment | None,
                      warned: bool) -> str:
    """Строка подписки — вся ссылкой на «💳 Подписка»: чем она кончится. На паузе — просто конец: о самой паузе
    говорит строка ниже (`access_line`). Год — только не текущий."""
    if end is None:
        text = "🔴 истекла" if expired else "бессрочная"
    elif expired:
        text = f"🔴 истекла {clock.dt(end)}"
    elif warned and not paused:
        text = f"🟡 истекает {clock.dt(end)}"
    else:
        text = f"до {clock.dt(end)}"
    return deep_link(bot_username, SUB_PAYLOAD, f"💳 Подписка {text}")


def access_line(clock: Clock, closed: Closed, *, resets_at: Moment, pause_until: Moment | None) -> str:
    """Почему доступа нет и когда вернётся — жирным; доступ есть — пусто. Приостановка администратора бывает без
    срока (`pause_until` — `None`)."""
    if not closed:
        return ""
    if closed == "admin":
        text = "Доступ приостановлен администратором"
    elif closed == "traffic":
        text = (f"Трафик исчерпан — доступ приостановлен. Обновится {clock.date(resets_at)} в "
                f"{clock.clock_bare(resets_at)}")
    else:
        until = f" до {clock.dt_bare(pause_until)}" if pause_until is not None else ""
        text = f"⏸️ На паузе{until} — доступ приостановлен"
    return f"<b>{text}</b>"


def traffic_line(used: int, limit: int, bonus: int = 0) -> str:
    """«📊 Потребление: 12,3 из 100 ГБ», с добавкой — «12,3 из 100(+50) ГБ»; без предела — «12,3 ГБ (безлимит)»."""
    if limit:
        unit, ub = unit_for(used, limit, bonus)
        extra = f"(+{amount(bonus, ub)})" if bonus else ""
        return f"📊 Потребление: {amount(used, ub)} из {amount(limit, ub)}{extra} {unit}"
    return f"📊 Потребление: {volume(used)} (безлимит)"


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


def main_text(name: str, server: str, subscription: str, access: str, traffic: str, devices: str) -> str:
    """Главная тремя абзацами: имя; сервер, подписка и почему доступа нет; расход и устройства."""
    lines = [head(f"👋 {_e(name)}"), "", server, subscription]
    if access:
        lines.append(access)
    return "\n".join([*lines, "", traffic, devices])


__all__ = ["Closed", "DEVICES", "HELP", "HELP_ANDROID", "HELP_APPLE", "HELP_MAC", "HELP_SKIP", "HELP_WINDOWS",
           "HELD_DEVICES", "HELD_EMPTY", "Owner", "RF_BUTTON", "RF_NAME", "Rf", "SUBSCRIPTION", "SUB_PAYLOAD",
           "access_line", "devices_short", "held_row", "held_tail", "main_text", "server_line", "subscription_line",
           "traffic_line"]
