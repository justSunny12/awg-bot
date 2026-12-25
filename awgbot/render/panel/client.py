"""client.py — слова главной пользователя: имя, почему доступа нет, таблица фактов (сервер, доступ через шлюзы, расход
за месяц, устройства) и раскрываемый блок подписки, которая истекает, истекла или на паузе; подписи кнопок главной.

Что показать, решает обработчик по ответам агента; здесь — только слова и их склейка. Слова-кнопки приходят готовыми.
Имена — экранируются здесь; даты — часами показа (`Clock`) того же события.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Final, Literal

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.timeutil import left_brief
from awgbot.render.units import amount, unit_for, volume

RF_NAME: Final = "РФ-доступ"

# ── подписи кнопок главной (ряд выдачи — `render/issue`) ─────────────────────
DEVICES: Final = "📱 Устройства"
SUBSCRIPTION: Final = "💳 Подписка"
HELP: Final = "❓ Как подключить"
RF_BUTTON: Final = f"🇷🇺 {RF_NAME}"
RF_TUNE: Final = "настроить"
TRAFFIC: Final = "📊 Потребление"
RENEW: Final = "Продлить — у администратора"
# выбор устройства для настройки
HELP_APPLE: Final = "🍎 iPhone / iPad"
HELP_ANDROID: Final = "🤖 Android"
HELP_WINDOWS: Final = "🪟 Windows"
HELP_MAC: Final = "🍏 Mac"
HELP_SKIP: Final = "✅ Настрою сам"

# почему доступа нет — от самой сильной причины; истёкшую подписку говорит её же строка
Closed = Literal["", "admin", "traffic", "paused"]
Rf = Literal["", "off", "down", "up"]    # доступ через шлюзы глазами профиля; пусто — профилю не выдан


def server_line(ok: bool, rf: Rf) -> str:
    """Строка сервера — про сервер, а не про доступ человека; рядом — доступ через шлюзы, если он выдан."""
    line = "🟢 Сервер доступен" if ok else "🔴 Сервер не отвечает"
    if not rf:
        return line
    label = f"🇷🇺 {RF_NAME}"
    word = {"off": f"{label} выкл", "up": f"{label} 🟢", "down": f"{label} 🔴 недоступен"}[rf]
    return f"{line} · {word}"


def main_page(name: str, access: str, rows: Iterable[tuple[str, str]], ending: str, *actions: str) -> str:
    """Главная: имя, почему доступа нет, факты, подписка — раскрываемым блоком, пока о ней есть что сказать, и ряды
    кнопок."""
    return "".join([rich.head(f"👋 <b>{_e(name)}</b>"), access and rich.para(access), rich.facts(rows), ending, *actions])


def server_fact(ok: bool) -> tuple[str, str]:
    """Про сервер, а не про доступ человека."""
    return "Сервер", "🟢 доступен" if ok else "🔴 не отвечает"


def rf_fact(rf: Rf, tune: str) -> tuple[str, str]:
    """Доступ через шлюзы, если он выдан; `tune` — слово-кнопка настройки, нет её — пусто."""
    word = {"off": "выкл", "up": "🟢 работает", "down": "🔴 недоступен"}[rf]
    return RF_BUTTON, f"{word} · {tune}" if tune else word


def access_line(clock: Clock, closed: Closed, *, resets_at: Moment, pause_until: Moment | None) -> str:
    """Почему доступа нет и когда вернётся — жирным; доступ есть — пусто. Приостановка администратора бывает без
    срока (`pause_until` — `None`)."""
    if not closed:
        return ""
    if closed == "admin":
        text = "Доступ приостановлен администратором"
    elif closed == "traffic":
        text = f"Трафик исчерпан — доступ приостановлен. Обновится {clock.tg_dt(resets_at)}"
    else:
        until = f" до {clock.tg_dt(pause_until)}" if pause_until is not None else ""
        text = f"⏸️ На паузе{until} — доступ приостановлен"
    return f"<b>{text}</b>"


def traffic_fact(used: int, limit: int, bonus: int = 0) -> tuple[str, str]:
    """«12,3 из 100 ГБ», с добавкой — «12,3 из 100(+50) ГБ»; без предела — «12,3 ГБ (безлимит)»."""
    if not limit:
        return TRAFFIC, f"{volume(used)} (безлимит)"
    unit, ub = unit_for(used, limit, bonus)
    extra = f"(+{amount(bonus, ub)})" if bonus else ""
    return TRAFFIC, f"{amount(used, ub)} из {amount(limit, ub)}{extra} {unit}"


def devices_count(used: int, limit: int, held: int, owner: str | None) -> str:
    """Простым текстом — подпись двери в список: «2 из 3 (+1 от профиля Петя)»; переданное — от одного (`owner`) или
    от нескольких; без предела — «2»."""
    source = f"от профиля {owner}" if owner is not None else "от друзей"
    return f"{used}" + (f" из {limit}" if limit else "") + (f" (+{held} {source})" if held else "")


def no_devices(limit: int) -> str:
    return "пока нет" + (f" · можно добавить до {limit}" if limit else "")


# ── подписка на главной ──────────────────────────────────────────────────────
Ending = Literal["", "expiring", "expired", "paused", "halted"]    # halted — приостановил администратор


def ending_fold(clock: Clock, ending: Ending, *, end: Moment | None, balance: int, until: Moment | None,
                frozen_s: int) -> str:
    """Подписка, о которой есть что сказать: истекает, истекла, на паузе. Действует или без срока — пусто: у неё свой
    раздел в панели."""
    if not ending:
        return ""
    rows: list[tuple[str, str]] = []
    more = ""
    if ending in ("paused", "halted"):
        state = f"⏸️ на паузе до {clock.tg_d(until)}" if until is not None else "⏸️ на паузе"
        if until is not None:
            rows.append(("Пауза до", clock.tg_dt(until)))
        if ending == "halted":
            rows.append(("Паузу поставил", "администратор"))
        rows.append(("После паузы останется", left_brief(frozen_s)))
    else:
        state = "🔴 истекла" if ending == "expired" else "🟡 истекает"
        if end is not None:
            state += f" {clock.tg_r(end)}"
            rows.append(("Окончание", clock.tg_dt(end)))
        if ending == "expired":
            more = rich.para(RENEW)
        else:
            rows.append(("⏸️ Приостановка", f"{balance} дн. доступно"))
    return rich.fold(f"{SUBSCRIPTION} · {state}", rich.facts(rows), more)


__all__ = ["Closed", "DEVICES", "Ending", "HELP", "HELP_ANDROID", "HELP_APPLE", "HELP_MAC", "HELP_SKIP", "HELP_WINDOWS",
           "RF_BUTTON", "RF_NAME", "RF_TUNE", "RENEW", "Rf", "SUBSCRIPTION", "TRAFFIC", "access_line", "devices_count",
           "ending_fold", "main_page", "no_devices", "rf_fact", "server_fact", "server_line", "traffic_fact"]
