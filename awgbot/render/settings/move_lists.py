"""move_lists.py — слова списков переезда под «🔧 Сервис»: кто ещё не переехал, кто успел переехать до отмены, кто потеряет
связь при завершении. Строка — устройство и чьё оно; в пути — сколько их и страница, под таблицей — что с ними делать."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render import device_label
from awgbot.render.lists import page_label
from awgbot.render.profiles.roster import NO_OWNER
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

PENDING: Final = "Ещё не переехали"
ORPHANS: Final = "Успели переехать"
DROPPING: Final = "Потеряют связь"

PENDING_NOTE: Final = ("Каждому нужно заново получить конфигурацию — ссылкой, QR или файлом — и импортировать её; "
                       "прежняя работает до завершения переезда")
ORPHANS_NOTE: Final = ("Они работают через новый интерфейс, а выдаются снова прежние конфигурации. Прежде чем снимать новый "
                       "интерфейс, перенастрой их на старый")
DROPPING_NOTE: Final = "После завершения переезда эти устройства останутся без доступа, пока их не настроят заново"
ALL_MOVED: Final = "Все недавно активные устройства уже на новом интерфейсе"
NO_ORPHANS: Final = "Переехавших до отмены нет"
IDLE: Final = "Переезд сейчас не идёт"
STALE: Final = f"{IDLE} — экран устарел"


def device(name: str, *, gateway: bool) -> str:
    """Подпись устройства простым текстом; устройство шлюза — со значком шлюза."""
    return f"{device_label.GATEWAY} {name}" if gateway else name


def plain(label: str) -> str:
    """Подпись устройства без двери."""
    return _e(label)


def owner(name: str | None) -> str:
    """Чьё устройство; `None` — профиля среди людей нет."""
    return NO_OWNER if name is None else _e(name)


def page(steps: Sequence[Step], here: str, rows: Iterable[tuple[str, str]], turns: str, note: str, *, count: int,
         at: tuple[int, int]) -> str:
    """Список; строк нет — `note` говорит, что список пуст, и счёта в пути нет."""
    return "".join([rich.path(*steps, Step(here), tail=str(count) if count else "", page=page_label(*at)), rich.table(rows),
                    turns, rich.para(note)])


def idle(steps: Sequence[Step]) -> str:
    """«Потеряют связь» по ссылке, когда переезд уже не идёт."""
    return rich.path(*steps, Step(DROPPING)) + rich.para(IDLE)


__all__ = ["ALL_MOVED", "DROPPING", "DROPPING_NOTE", "IDLE", "NO_ORPHANS", "ORPHANS", "ORPHANS_NOTE", "PENDING",
           "PENDING_NOTE", "STALE", "device", "idle", "owner", "page", "plain"]
