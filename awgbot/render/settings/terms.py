"""terms.py — слова, общие экранам настроек: разделы (строка корня, шаг пути), приглашения к вводу значения и отказы
записи."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

ROOT: Final = "Настройки"
NOTIFY: Final = "🔔 Уведомления"
SERVER: Final = "🖥 Сервер AWG"
SSH: Final = "🛡 SSH-доступ"
MAIL: Final = "✉️ E-mail"
SUBS: Final = "💳 Подписки"
BACKUPS: Final = "💾 Бэкапы"
MONITOR: Final = "🩺 Мониторинг"
SERVICE: Final = "🔧 Сервис"
UPDATES: Final = "⬆️ Обновления"
EVENTS: Final = "👥 События профилей"
RESOLVER: Final = "🔒 Свой резолвер"
UNREAD: Final = "не определены"         # порт и подсеть: служба хоста не ответила
EDIT: Final = "изменить"                   # глагол строки, значение которой вводят или выбирают слоем
CHANGE: Final = "сменить"                  # глагол строки, значение которой меняет другой экран
WHOSE: Final = rich.NEST                   # строка под адресом DNS — чей он; подписи нет, по отступу она и подсвечивается
# строки, которые подсвечивает и мастер ящика, вернувшись туда, откуда начат: «Уведомления» и «Бэкапы»
ALERTS_MAIL: Final = "Аварии на e-mail"
COPIES_WHERE: Final = rich.NEST + "куда"
# переезд кончился, пока экран переезда под «Сервисом» висел: списки, вопросы и их кнопки говорят одно
MIG_IDLE: Final = "Переезд сейчас не идёт"
MIG_STALE: Final = f"{MIG_IDLE} — экран устарел"

EMPTY: Final = "Пусто — значение обязательно"


def unwritable(file: str, line: int) -> str:
    """Отказ записи: файл правили руками и он не разбирается; `line` — строка ошибки (0 — не узнать)."""
    place = f" (строка {line})" if line else ""
    return (f"Не сохранено: файл {file or 'настроек'} не разбирается{place} — исправь его в терминале. Действуют последние принятые "
            "значения")


def step(section: str) -> str:
    """Имя раздела без значка — шаг пути."""
    return section.split(" ", 1)[-1]


def page(steps: Sequence[Step], here: str, rows: Iterable[tuple[str, str]], note: str = "", *, lead: str = "",
         tail: str = "") -> str:
    """Экран раздела: путь, таблица «значение и чем его менять», `tail` — что не так сейчас, `note` — пояснение словами
    (экрану, который говорит за себя, оно не нужно)."""
    return "".join([rich.path(*steps, Step(step(here))), rich.para(lead) if lead else "", rich.facts(rows), tail,
                    rich.quote(*note.split("\n"), more=True) if note else ""])


# ── ввод значения ────────────────────────────────────────────────────────────
def ask(title: str, now: str, *hint: str) -> tuple[str, ...]:
    """Приглашение: что вводят, что стоит сейчас (HTML; пусто — нечего назвать) и подсказка."""
    return rich.para(f"✏️ <b>{title}</b>" + (f" · сейчас {now}" if now else "")), rich.para(*hint)


def code(value: object, unit: str = "") -> str:
    return f"<code>{_e(value)}</code>{unit}"


def plain(value: object) -> str:
    return _e(value)


def ask_number(title: str, now: int, lo: int, hi: int, unit: str) -> tuple[str, ...]:
    return ask(title, code(now, unit), f"Пришли число от {lo} до {hi}{unit}")


def bad_number(title: str, lo: int, hi: int, unit: str) -> str:
    return f"{title} — число от {lo} до {hi}{unit}, попробуй ещё раз"


def hour(value: int) -> str:
    return f"{value:02}:00"


def every(minutes: int) -> str:
    """Частота опроса: строка раздела в корне и у себя."""
    return f"раз в {minutes} мин"


def ask_hour(title: str, now: int) -> tuple[str, ...]:
    return ask(title, code(hour(now)), "Пришли час от 0 до 23")


def bad_hour(title: str) -> str:
    return f"{title} — час от 0 до 23, попробуй ещё раз"


def too_long(what: str, most: int) -> str:
    return f"{what} длиннее {most} знаков — пришли короче"


__all__ = ["ALERTS_MAIL", "BACKUPS", "CHANGE", "COPIES_WHERE", "EDIT", "EMPTY", "EVENTS", "MAIL", "MIG_IDLE",
           "MIG_STALE", "MONITOR", "NOTIFY", "RESOLVER", "ROOT", "SERVER", "SERVICE", "SSH", "SUBS", "UNREAD",
           "UPDATES", "WHOSE", "ask", "ask_hour", "ask_number", "bad_hour", "bad_number", "code",
           "every", "hour", "page", "plain", "step", "too_long", "unwritable"]
