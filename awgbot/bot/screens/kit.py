"""kit.py — форма экрана бота: факты одной пачкой, сборка — чистая функция, реестр экранов роли.

Экран — запись реестра: тип фактов `F` (замороженный датакласс, поля — ответы договоров агента), `reads` (факты
ОТЛОЖЕННЫМИ чтениями клиента) и `build` (текст и кнопки из фактов). Показ — ровно один обход к агенту и одна
читающая транзакция (`show`); чтение, зависящее от ответа другого чтения, запрещено — такой факт нужен — значит, его
должен дать договор владельца (поле, чтение по набору, чтение-перечень). Сторож (`tests/unit/test_bot_screens_rounds.py`):
подставной агент считает обходы — по всему реестру `rounds == 1` на показ; нажатие с действием — «≤ 1 действие + 1
пачка» (перечень исключений — `client.TWO_ACTS`).

Экран не зависит от Telegram: текст — строка HTML бота, кнопки — `Button` этого файла (в `InlineKeyboardMarkup`
их переводит `bot/kit/`). Слов в `build` нет — только `bot/texts/**` и `render`; литералов для человека в
`screens/**` нет (сторож литералов). Экран вне события (итог после перезапуска, событие живого меню) — тот же
`show` с актором аккаунта чата; прежней «сборки без события» нет.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Final, Generic, Mapping, Protocol, TypeVar

from awgbot.agent.access.model import Who
from awgbot.bot.agent.client import Agent
from awgbot.bot.roles import BotRole, HumanRole
from awgbot.proto.types import Max
from awgbot.render.clock import Clock

F = TypeVar("F")

MAX_BUTTONS: Final = 10                          # кнопок на экране
PAIR_LABEL_MAX: Final = 18                       # знаков подписи в ряду по две
TEXT_MAX: Final = 4096                           # знаков сообщения
TOAST_MAX: Final = 200                           # знаков всплывашки


@dataclass(frozen=True)
class Button:
    """Кнопка экрана: подпись и либо данные нажатия (упакованный колбэк роли, ≤ 64 байт — предел Telegram), либо
    ссылка (`url`: `https://t.me/<бот>?start=…`, ссылка на бот шлюза)."""
    text: Annotated[str, Max(64)]
    data: Annotated[str, Max(64)] = ""
    url: Annotated[str, Max(256)] = ""


Rows = tuple[tuple[Button, ...], ...]


@dataclass(frozen=True)
class Parts:
    """Готовый экран: текст (HTML бота) и ряды кнопок (`()` — без клавиатуры)."""
    text: str
    rows: Rows = ()


@dataclass(frozen=True)
class Look:
    """Чем экран показывается — не факты предметной области: часы показа (пояс и один опорный момент «сейчас» на
    экран), короткое имя этого бота для ссылок `/start` (пусто — `getMe` ещё не прошёл: ссылки — текстом), чат и
    роль смотрящего, слова роли бота, страница списка, итог только что сделанного первой строкой, неприменённые
    отметки диалога (выбор с отложенным применением, «✅ Применить»)."""
    clock: Clock
    me: str
    chat: int
    who: Who
    role: HumanRole
    words: BotRole
    page: int = 0
    note: str = ""
    draft: Mapping[str, object] = field(default_factory=dict)


class Screen(Protocol, Generic[F]):
    kind: str                                    # имя в реестре: main, cl, dev, gw, set_fw …
    roles: frozenset[HumanRole]                  # кому экран открыт — сверяется до чтений
    needs: frozenset[str]                        # операции «<атрибут клиента>.<операция>», без которых экрана нет:
                                                 # все должны быть `Agent.serves` у сборки, иначе экран не в реестре

    def reads(self, agent: Agent, look: Look, ref: int) -> F:
        """Факты экрана отложенными чтениями: датакласс `F`, каждое поле — `agent.<модуль>.<чтение>(…)` (факт,
        без которого экран обязан показаться, — `soft(…)`). Смотрит только на `look` и `ref`."""
        ...

    def build(self, facts: F, look: Look, ref: int) -> Parts | None:
        """Чистая функция: ни агента, ни хранилища, ни часов (только `look.clock`), ни настроек, ни Telegram.
        `None` — экрана нет (чужая или исчезнувшая цель): обработчик отвечает «кнопка устарела»."""
        ...


class Registry(Protocol):
    """Реестр экранов роли бота: собирается из `screens/<раздел>/` по слову роли и по `Agent.serves`."""

    def get(self, kind: str) -> Screen[object] | None:
        """Экран по имени; `None` — его нет у этой сборки (обработчик раздела, которого нет, отвечает словами
        гостевого экземпляра либо «кнопка устарела»)."""
        ...

    def kinds(self) -> frozenset[str]:
        """Имена экранов роли."""
        ...


async def show(screen: Screen[F], agent: Agent, look: Look, ref: int = 0) -> Parts | None:
    """Один обход к агенту: `facts = await agent.batch(screen.reads(agent, look, ref))` — одна читающая транзакция
    агента — и `screen.build(facts, look, ref)`. Агент не ответил — `AgentDown` с `screen = (kind, ref)`."""
    ...


__all__ = ["Button", "F", "Look", "MAX_BUTTONS", "PAIR_LABEL_MAX", "Parts", "Registry", "Rows", "Screen",
           "TEXT_MAX", "TOAST_MAX", "show"]
