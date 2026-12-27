"""health.py — слова «🩺 Здоровье» шлюза и вопроса «🚑 Восстановить»: проверки монитора по кодам, железо, исходы.

На экран идут только проверки с бедой: 🔴 — проверка не прошла, 🟡 — проверить нечем или обвязка чинится сама;
выключенное и прошедшее не выводится. Имя проверки и пояснение — по кодам договора шлюза: у каждого кода своё слово
(незнакомое пояснение — без слов, имя проверки остаётся). Чужое с хоста (имена цепочек, интерфейсов, адреса,
текст системы) экранируется здесь.

Величины нет — строки нет: «не узнать» не выглядит «в порядке». SMART без вердикта не назван вовсе, питание без слова
платы — тоже. Проверки, которые не ответили к сроку, — так и сказано, а не «проблем нет».
"""
from __future__ import annotations

import html
from collections.abc import Iterable, Mapping
from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.gateway import why
from awgbot.render.gateways import checks, terms
from awgbot.render.gateways.checknotes import NOTES, Note, note
from awgbot.render.gateways.terms import REFRESH, REPAIR
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import num
from awgbot.render.units import GIB, amount

MIB: Final = 1024 ** 2
TITLE: Final = terms.HEALTH
NONE: Final = "🟢 проблем нет"
UNANSWERED: Final = "🟡 проверки не ответили вовремя"   # живой замер не уложился в срок: итог не узнан
NOT_MEASURED: Final = "Железо шлюз ещё не мерил после перезапуска — замер придёт с ближайшим тактом"
# строки таблицы железа
RAM: Final = "RAM"
DISK: Final = "Диск"
POWER: Final = "Питание"
MODULE: Final = "Модуль awg"
SMART_FAIL: Final = "🔴 SMART сообщает о сбое"
SMART_OK: Final = "SMART в порядке"
POWER_OK: Final = "в порядке"
REPLACE_DISK: Final = "Замени носитель: настройки шлюза сохраняются в резервную копию сервера AWG"
CHECK_POWER: Final = "Проверь блок питания"
# исходы «🚑 Восстановить»
REPAIRED: Final = "Шлюз восстановлен"
GOING: Final = "Перезапуск обвязки начат и ещё идёт — итог в «🩺 Здоровье» через пару минут"
UNSURE: Final = "Начат ли перезапуск обвязки, не узнать — загляни в «🩺 Здоровье» через пару минут"
EARLY: Final = "обвязку перевыставляли меньше 10 минут назад"
FAILED: Final = "обвязка не применилась"
APPLYING: Final = "шлюз сейчас применяет настройки"



# занятая обвязка шлюза (`busy{why}`): ничего не тронуто
BUSY: Final[Mapping[str, str]] = {
    "applying": APPLYING,
    **{code: why.APPLY[code][1](code, 0) for code in ("activating", "retrying", "unit_unread")},
}

def lines(mark: str, rows: Iterable[tuple[str, Note | None]], clock: Clock) -> str:
    """Строки проверок одного знака таблицей: имя слева, пояснение справа."""
    return rich.table([(f"{mark} {checks.name(code)}", note(n, clock)) for code, n in rows])


def head(host: str) -> str:
    """Подпись первой строки — машина шлюза; она же — подпись подсветки исхода."""
    return f"🩺 <b>{html.escape(host, quote=False)}</b>"


def problems(n: int) -> str:
    return f"🔴 проблем: {n}"


def power_bad(codes: Iterable[str]) -> str:
    return f"⚠️ {checks.throttle(codes)}"


def power_was(codes: Iterable[str]) -> str:
    return f"{POWER_OK}; с загрузки было: {checks.throttle(codes)}"


def ram_free(n: int) -> str:
    return f"свободно {amount(n, MIB)} МБ"


def disk_free(n: int) -> str:
    """Меньше 10 ГБ — с дробью, больше — целыми: дробь у большого числа ничего не говорит."""
    shown = amount(n, GIB) if n < 10 * GIB else num(round(n / GIB))
    return f"свободно {shown} ГБ"


def module(version: str, kernels: int | None) -> str:
    """Версия модуля; ядер несколько и собран для всех — так и сказано: у одного ядра это ничего не сообщает."""
    tail = f" · для всех ядер ({kernels})" if kernels is not None else ""
    return html.escape(version, quote=False) + tail


def foot(clock: Clock, at: Moment, refresh: str) -> str:
    return rich.foot(f"замер {clock.tg_r(at)} {refresh}")


def ask(name: str, carries: bool) -> tuple[str, ...]:
    """Вопрос «Восстановить?»: перерыв РФ-доступа называется, только если шлюз несёт трафик."""
    cut = " — РФ-доступ у всех прервётся на секунды" if carries else ""
    return (rich.para(f"🚑 <b>Восстановить {html.escape(name, quote=False)}?</b>"),
            rich.para(f"Переставлю правила шлюза и переподниму линк{cut}"))


def not_repaired(reason: str) -> str:
    """Отказ простым текстом: его экранирует показ."""
    return f"Шлюз не восстановлен: {reason}. Повтори через минуту"


def failed_why(code: str, detail: str) -> str:
    """Почему не поднялось: текст системы, а нет его — слова кода обвязки; нет и их — общие."""
    return detail.strip() or why.cfg_why(code) or FAILED


__all__ = ["APPLYING", "BUSY", "CHECK_POWER", "DISK", "EARLY", "FAILED", "GOING", "MODULE", "NONE",
           "NOTES", "NOT_MEASURED", "POWER", "POWER_OK", "RAM", "REFRESH", "REPAIR", "REPAIRED", "REPLACE_DISK",
           "SMART_FAIL", "SMART_OK", "TITLE", "UNANSWERED", "UNSURE", "ask", "disk_free",
           "failed_why", "foot", "head", "lines", "module", "not_repaired", "note", "power_bad", "power_was",
           "problems", "ram_free"]
