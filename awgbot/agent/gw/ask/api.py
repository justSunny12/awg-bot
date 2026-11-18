"""api.py — договор gw.ask и порт `Asker` для владельцев вопросов.

Кто ответил первым (чат бота шлюза или терминал шлюза), тот и решил: второму — `failed{why: stale}`. Ответ называет
отпечаток серверного значения, которое человек видел: сервер прислал другое — ответ не применяется.

Модуль объявляет ядру (`gw/ask/build.py` → `Built`): шаг старта `gw.ask.announce` (после подъёма сокета агента:
событие о каждом висящем вопросе, о котором очередь ещё не говорит). Выпускает `evt_gateway_question_pending`,
`evt_gateway_question_closed` (ключ обновляемого сообщения `q:{section}`). Порт `Asker` исполняют `gw/rekey/serves.py`,
`gw/cfg/serves.py`, `gw/keep/serves.py`; привязка — сборка роли.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.ask.model import Answered, CloseHow, Question, Section
from awgbot.agent.wire.gwchan.doc import Print
from awgbot.proto.ops import act, read


class Asker(Protocol):
    """Владелец вопросов своих разделов. Порт, а не событие: ответ человека должен примениться и вернуть исход в
    том же вызове."""

    def sections(self) -> tuple[Section, ...]:
        """Разделы, чьи вопросы ведёт владелец."""

    def pending(self) -> list[Question]:
        """Висящие вопросы своих разделов, уже без потерявших смысл (стоящее поменяли руками): считает на лету,
        ничего не пишет."""

    def answer(self, section: Section, server_print: Print, accept: bool) -> Answered:
        """Применить ответ и поставить ответ серверу в очередь канала. Отпечаток не тот или вопроса нет —
        `failed{why: stale}`; потерявший смысл вопрос владелец здесь же снимает (`gw.ask.closed`). Прочие отказы — как
        у операции `answer` договора."""


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def questions(self) -> list[Question]:
        """Висящие вопросы в порядке `ORDER`. Чтение чистое: вопрос, потерявший смысл после ручной правки, в ответ
        не попадает, а снимает его такт владельца или ближайший `answer`. Мгновенная (владельцы читают хост)."""

    @act(time="script")
    @rule(ADMINS, via=ON_HOST)
    def answer(self, section: Section, server_print: Print, accept: bool) -> Answered:
        """Ответить на вопрос: `accept` — принять серверное значение, иначе оставить своё (то же значение больше не
        спрашивается). Второму клиенту — `failed{why: stale}`. Обвязка занята — `busy{why: applying}`, вопрос
        остаётся. Принять не удалось — `failed{why: NotApplied, detail, back_detail}`. Событие
        `evt_gateway_question_closed{how: answered}` (зовёт владелец через `closed`). Долгая (аплинк — до 2 минут)."""

    @act
    @internal
    def asked(self, section: Section) -> None:
        """Вопрос раздела повис: `evt_gateway_question_pending`. Вопрос о копии настроек другого вида закрывает
        прежний (`closed(how=superseded)`). Зовёт владелец в своей транзакции. Мгновенная."""

    @act
    @internal
    def closed(self, section: Section, how: CloseHow) -> None:
        """Вопрос перестал висеть: `evt_gateway_question_closed` (закрывает нить и обновляемое сообщение вопроса).
        Зовёт владелец в своей транзакции. Мгновенная."""

    @act
    @internal
    def announce(self, again: bool = False) -> list[Section]:
        """Событие о каждом висящем вопросе, о котором очередь ещё не говорит. `again` — после смены бота шлюза
        (прежний бот вопрос показывал, новый — нет; зовёт `gw.cfg` действием после доставки
        `evt_gateway_bot_token_switched`). Ответ — разделы, о которых выпущено. Мгновенная."""


_ALL: Final = frozenset({"questions", "answer", "asked", "closed", "announce"})
SERVED: Final = {"gateway": _ALL}
