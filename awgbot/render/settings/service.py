"""service.py — слова «🔧 Сервис»: живость AWG, часовой пояс показа, ход переезда и перезапуски AWG и бота.

Пояс называется так же, как в подвалах экранов: «UTC+5», а имя базы поясов — в пояснении. Чей пояс — сервера или
заданный здесь; нераспознанный ключ — строкой сверху: действует пояс сервера. Кого касаются ↑ и ↓ — тоже в пояснении.
"""
from __future__ import annotations

from datetime import timezone
from typing import Final

from awgbot.common.clock import show_zone
from awgbot.render.clock import Clock
from awgbot.render.moment import tz_label
from awgbot.render.settings import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.units import plural_ru

AWG: Final = "🖥 AWG"
ZONE: Final = "🕒 Часовой пояс"
ARROWS_SAID: Final = "↑ и ↓ у трафика"
ARROWS: Final = f"📊 {ARROWS_SAID}"
MOVE: Final = "🚚 Переезд"
ORPHANS: Final = "⚠️ Переехали до отмены"
PENDING: Final = "кто не переехал"
DOWN: Final = "🔴 не отвечает"
UNMEASURED: Final = "ещё не мерили"
MOVING_EMPTY: Final = "идёт"

MOVING: Final = "🚚 Пока идёт переезд, выдаются только новые конфигурации"
RESTART_AWG: Final = "🔁 Перезапуск AWG"
RESTART_BOT: Final = "🔁 Перезапуск бота"
START: Final = "🚚 Начать переезд"
FINISH: Final = "✅ Завершить переезд"
CANCEL: Final = "↩️ Отменить переезд"
KEYS: Final = "🔑 Ключи линка"
NOTE: Final = "Перезапуск AWG рвёт соединения на несколько секунд, перезапуск бота не влияет на пользователей."
AS_SERVER: Final = "как у сервера"
SET_HERE: Final = "задан здесь"
ARROWS_NOTE: Final = "Настройки отображения ↑ (upload) и ↓ (download) у трафика затрагивают только экраны администратора"

# ── перезапуски ──────────────────────────────────────────────────────────────
AWG_ASK: Final = "🔁 <b>Перезапустить AWG?</b>"
AWG_COST: Final = "Все соединения оборвутся на несколько секунд и поднимутся сами"
BOT_ASK: Final = "🔁 <b>Перезапустить бота?</b>"
BOT_COST: Final = "Вернётся через несколько секунд; сервер и соединения не трогаются"
RESTART: Final = "🔁 Перезапустить"
AWG_DONE: Final = "AWG перезапущен"
BOT_GOING: Final = "🔁 Бот перезапускается — вернётся через несколько секунд"

# ── пояс ─────────────────────────────────────────────────────────────────────
ZONE_TITLE: Final = "Часовой пояс"
ZONE_HINT: Final = "Пришли сдвиг или имя пояса, например <code>+3</code> или <code>Europe/Berlin</code>"
OTHER: Final = "✏️ Другой"
LIKE_SERVER: Final = "Как у сервера"
ZONE_TO_SERVER: Final = "Часовой пояс — как у сервера"
# отказ ввода показывается простым текстом: разметки в нём нет
NO_SUCH_ZONE: Final = "Такого пояса нет — нужен сдвиг, например +3, или имя вида Europe/Berlin"


def alive(at: str) -> str:
    """AWG поднят; `at` — когда мерили (HTML: момент рисует Telegram)."""
    return f"🟢 работает, замер {at}"


def zone(label: str, host: str = "") -> str:
    """Пояс показа; `host` — метка пояса сервера, когда он другой."""
    return f"{_e(label)} (у сервера {_e(host)})" if host else _e(label)


def bad_zone(value: str) -> str:
    return f"⚠️ Часовой пояс {terms.code(value)} не распознан — взят пояс сервера"


def offset(name: str, clock: Clock) -> str:
    """Метка пояса по имени, как в подвалах: «UTC+5» в момент показа; имени не разобрать — «UTC»."""
    return tz_label(clock.now, show_zone(name, timezone.utc))


def zone_note(name: str, whose: str, host: str = "") -> str:
    """Строка пояснения: имя действующего пояса, чей он и что по нему идёт; `host` — имя пояса сервера, когда задан
    другой."""
    return (f"Часовой пояс — {_e(name)}, {whose}" + (f"; у сервера — {_e(host)}" if host else "")
            + ". По нему — все даты в боте, а с момента смены и расписания")


def progress(profiles: tuple[int, int], devices: tuple[int, int]) -> str:
    """Сколько переехало: (переехали, всего) профилей и устройств людей."""
    (pd, pt), (dd, dt) = profiles, devices
    return (f"{pd} из {pt} {plural_ru(pt, 'профиля', 'профилей', 'профилей')} · "
            f"{dd} из {dt} {plural_ru(dt, 'устройства', 'устройств', 'устройств')}")


def zone_said(was: str, now: str) -> str:
    """Всплывашка выбора пояса: было → стало; прежнего своего не было — «как у сервера»."""
    return f"Часовой пояс: {was or AS_SERVER} → {now}"


def zone_layer(label: str) -> str:
    return rich.para(f"🕒 <b>{ZONE_TITLE}</b> · сейчас {_e(label)}")


def awg_failed(why: str) -> str:
    return f"AWG не перезапущен: {why}"


def bot_failed(why: str) -> str:
    return f"Бот не перезапущен: {why}"


__all__ = ["ARROWS", "ARROWS_NOTE", "ARROWS_SAID", "AS_SERVER", "AWG", "AWG_ASK", "AWG_COST", "AWG_DONE", "BOT_ASK",
           "BOT_COST", "BOT_GOING", "CANCEL", "DOWN", "FINISH", "KEYS", "LIKE_SERVER", "MOVE", "MOVING",
           "MOVING_EMPTY", "NOTE", "NO_SUCH_ZONE", "ORPHANS", "OTHER", "PENDING", "RESTART", "RESTART_AWG",
           "RESTART_BOT", "SET_HERE", "START", "UNMEASURED", "ZONE", "ZONE_HINT", "ZONE_TITLE", "ZONE_TO_SERVER",
           "alive", "awg_failed", "bad_zone", "bot_failed", "offset", "progress", "zone", "zone_layer", "zone_note",
           "zone_said"]
