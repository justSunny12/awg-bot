"""params.py — слова «⚙️ Параметры РФ-доступа»: числа автомата и общих списков, слой выбора параметра, вопрос «выключить
для всех?» и исходы.

Числа автомата — те, что назвал агент: «5 из 10» он считает сам, экран не пересчитывает. Пояснение говорит то, чего по
строкам не видно: что делает порог, когда автомат переключит снова, как мерят без трафика и резерв, где живёт окно.
Период, равный нулю, своей фразы не получает: так автомат не мерит вовсе, и «раз в 0 мин» было бы неправдой.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.gateways.terms import NEVER
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import num
from awgbot.render.units import plural_ru

TITLE: Final = "⚙️ Параметры РФ-доступа"
OFF_LINE: Final = "РФ-доступ выключен — менять нечего, пока он не включён"
# строки таблицы — они же подписи подсветки и начало всплывашки выбора
PROBE: Final = "Такт проверки"
WINDOW: Final = "Окно"
LIMIT: Final = "Порог"
LISTS_EVERY: Final = "Обновление списков"
LISTS: Final = "📋 Списки"
REFRESH: Final = "обновить"
# слой выбора: заголовок и что значение решает
PROBE_HEAD: Final = "⏱ Такт проверки"
PROBE_HINT: Final = "Как часто проверять активный шлюз"
WINDOW_HEAD: Final = "🪟 Окно"
WINDOW_HINT: Final = "По скольким последним проверкам судить"
LIMIT_HEAD: Final = "📉 Порог"
LIMIT_HINT: Final = "Сколько неудач в окне — повод перейти на резерв"
LISTS_HEAD: Final = "📋 Обновление списков"
LISTS_HINT: Final = "Как часто обновлять общие списки"
OFF: Final = "☑️ Выключить РФ-доступ"
OFF_YES: Final = "☑️ Выключить"
OFF_DONE: Final = "РФ-доступ выключен"
NOT_REFRESHED: Final = "Списки не обновились: ни один источник не дал записей. Действуют прежние"


def seconds(n: int) -> str:
    return f"{n} с"


def checks(n: int) -> str:
    return f"{n} {plural_ru(n, 'проверка', 'проверки', 'проверок')}"


def pct(n: int) -> str:
    return f"{n}%"


def hours(n: int) -> str:
    return f"{n} ч"


def every_hours(n: int) -> str:
    return f"раз в {hours(n)}"


def limit(percent: int, need: int, window: int) -> str:
    """Порог: записанный процент и сколько неудач из скольких он значит у автомата."""
    return f"{pct(percent)} · {need} из {window}"


def lists(clock: Clock, count: int, at: Moment | None) -> str:
    return NEVER if at is None else f"{num(count)} · {clock.tg_r(at)}"


def _minutes(s: int) -> str:
    return f"{s // 60} мин" if s % 60 == 0 else seconds(s)


def note(need: int, again_s: int, idle_s: int, standby_s: int, sources: int) -> str:
    """Пояснение строками; `idle_s` — период замера без трафика (0 — мерят каждый такт), `standby_s` — резерва (0 — не
    мерят), `sources` — источников общих списков."""
    lines = [f"Неудач в окне {need} и больше — трафик переходит на резерв; повторно бот переключит не раньше чем через "
             f"{_minutes(again_s)}"]
    quiet = ("Пока через шлюз идёт трафик пользователей, он сам подтверждает, что путь жив; без трафика проверка реже, "
             "чтобы не выглядеть маячком") if idle_s else ""
    standby = f"Резерв проверяется раз в {_minutes(standby_s)}" if standby_s else ""
    if quiet or standby:
        lines.append(". ".join(one for one in (quiet, standby) if one))
    lines.append("Окно хранится в памяти: после перезапуска набирается заново")
    if sources:
        lines.append(f"Списки — из {sources} {plural_ru(sources, 'источника', 'источников', 'источников')}")
    return "\n".join(lines)


def layer(head: str, now: str, hint: str) -> tuple[str, ...]:
    """Слой выбора: что меняем и что стоит сейчас, зачем это значение; ряды кнопок кладёт клавиатура."""
    return rich.para(f"<b>{head}</b> · сейчас {now}"), rich.para(hint)


def said(row: str, now: str) -> str:
    """Всплывашка выбора — новым значением: прежнее видно было в слое."""
    return f"{row}: {now}"


def off_ask() -> tuple[str, ...]:
    return (rich.para("☑️ <b>Выключить РФ-доступ для всех?</b>"),
            rich.para("Российские сервисы снова будут ругаться на VPN; разрешения и списки сохранятся"))


def refreshed(count: int) -> str:
    return f"Списки обновлены: {num(count)} {plural_ru(count, 'запись', 'записи', 'записей')}"


def refreshed_partly(count: int, bad: int, total: int) -> str:
    """Часть источников подвела: обновлено не всё, число — сколько записей держится сейчас."""
    return (f"Списки обновлены не все: {bad} из {total} {plural_ru(total, 'источника', 'источников', 'источников')} "
            f"без записей. Сейчас {num(count)} {plural_ru(count, 'запись', 'записи', 'записей')}")


__all__ = ["LIMIT", "LIMIT_HEAD", "LIMIT_HINT", "LISTS", "LISTS_EVERY", "LISTS_HEAD", "LISTS_HINT", "NEVER",
           "NOT_REFRESHED", "OFF", "OFF_DONE", "OFF_LINE", "OFF_YES", "PROBE", "PROBE_HEAD", "PROBE_HINT", "REFRESH",
           "TITLE", "WINDOW", "WINDOW_HEAD", "WINDOW_HINT", "checks", "every_hours", "hours", "layer", "limit", "lists",
           "note", "off_ask", "pct", "refreshed", "refreshed_partly", "said", "seconds"]
