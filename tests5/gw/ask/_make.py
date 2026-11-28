"""Как тесты поднимают модуль `gw.ask` — все догадки о том, чего договор не называет, в одном месте.

Что из договора (`gw/ask/{api,model}.py`): пять операций (`questions`, `answer`, `asked`, `closed`, `announce`),
порт `Asker` владельцев вопросов (`sections`, `pending`, `answer`), порядок очереди `ORDER`, шаг старта
`gw.ask.announce` (после подъёма сокета), события `evt_gateway_question_pending` и `evt_gateway_question_closed`
(владелец в каталоге — `agent.gw.ask`); своих данных у модуля нет.

Сборка — по докстроке `gw/ask/build.py`:
1. `build(base, *, askers: Bind[tuple[Asker, ...]], queue: said.Said) -> Built[Api]` — место порта владельцев одним
   перечнем (берётся при вызове, не при сборке) и чтение очереди событий процесса (`recent(last, area, before)`).
2. Шаг старта `gw.ask.announce` зовёт `announce()` без `again` и объявлен с `after_listen=True`.
3. «Очередь уже говорит» о вопросе модуль узнаёт чтением очереди событий (последняя строка нити раздела), а не
   памятью процесса: на месте `queue` стенд ставит настоящую очередь ядра (`kernel.events.Queue`) над базой стенда,
   и каждый выпуск модуля ложится и в журнал стенда (`EventLog`, сверка с каталогом), и в эту очередь. Доставку
   прежним ботом тест изображает исходом доставки строк очереди (`deliver`); перезапуск процесса — сборкой заново
   над той же базой (`rebuild`).
4. Отказы владельца (`failed{why: stale}`, `busy{why: applying}`, `failed{why: NotApplied, …}`) модуль отдаёт
   клиенту как есть.

`Owner` — подставной владелец вопросов: по протоколу `Asker` (вызов не по подписи — провал теста), со своим
состоянием «что висит»; ответ на висящий вопрос с тем же отпечатком снимает вопрос и зовёт `gw.ask.closed`
(как обещает договор `answer`: событие закрытия зовёт владелец).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from awgbot.agent.gw.ask import needs as ask_needs
from awgbot.agent.kernel.events import Queue
from awgbot.agent.gw.ask.model import (AdminQ, Answered, Binding, KeepQ, LinkQ, MailQ, Question, Section, UplinkQ)
from awgbot.proto.errors import ApiError
from tests5.kit import Fake, FakeClock, Stand, bound, fake, stand

NAME = "gw.ask"
STEP = "gw.ask.announce"
PENDING = "evt_gateway_question_pending"
CLOSED = "evt_gateway_question_closed"

PRINT_A = "0123456789abcdef"
PRINT_B = "fedcba9876543210"


def what_of(section: Section) -> Any:
    """Вид вопроса раздела — образец по `model.py`."""
    if section == "link":
        return LinkQ(key_print="ab12 cd34", carries=True)
    if section == "uplink":
        return UplinkQ(key_print="ef56 7890", device="pi")
    if section == "admin":
        return AdminQ(adds=(Binding(subject="100000001", handle="admin_one"),), drops=())
    if section == "mail":
        return MailQ(parts=("box",))
    return KeepQ(other=section != "keep_same", source="srv-one", at=None, groups=("quiet", "monitor"))


def question(section: Section, server_print: str = PRINT_A) -> Question:
    field = section if section in ("link", "uplink", "admin", "mail") else "keep"
    return Question(section=section, server_print=server_print, **{field: what_of(section)})


class AskerPort:
    """Исполнение порта `Asker` над подставным `fake(Asker)`: у порта есть метод `answer`, а у `fake` это имя —
    сценарий (`Fake.answer(op, value)`); обёртка зовёт метод порта мимо сценария, с той же сверкой подписи и тем
    же журналом (`calls_of`, `ops`)."""

    def __init__(self, script: Any) -> None:
        self._script = script

    def _call(self, op: str) -> Callable[..., Any]:
        return Fake.__getattr__(self._script, op)

    # аргументы — как есть: подпись сверяет `fake` по протоколу (вызов не по подписи — `AssertionError`)
    def sections(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("sections")(*args, **kwargs)

    def pending(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("pending")(*args, **kwargs)

    def answer(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("answer")(*args, **kwargs)

    def calls_of(self, op: str) -> list[Any]:
        return self._script.calls_of(op)          # type: ignore[no-any-return]

    def ops(self) -> list[str]:
        return self._script.ops()                 # type: ignore[no-any-return]


class Owner:
    """Подставной владелец вопросов своих разделов (`gw.cfg`, `gw.rekey`, `gw.keep`) по протоколу `Asker`."""

    def __init__(self, sections: tuple[Section, ...], name: str = "") -> None:
        self.sections = sections
        self.hanging: dict[Section, Question] = {}
        self.ask: Any = None                          # исполнитель `gw.ask` (владелец зовёт `closed`)
        self.outcome: Callable[[Section, str, bool], Answered] | None = None    # свой исход ответа
        self.script = fake(ask_needs.Asker, name or "gw.ask.Asker/" + ",".join(sections))
        self.script.answer_with("sections", lambda: self.sections)
        self.script.answer_with("pending", lambda: [self.hanging[s] for s in self.sections if s in self.hanging])
        self.script.answer_with("answer", self._answer)
        self.port = AskerPort(self.script)

    def hang(self, q: Question) -> Question:
        assert q.section in self.sections, "вопрос чужого раздела"
        self.hanging[q.section] = q
        return q

    def _answer(self, section: Section, server_print: str, accept: bool) -> Answered:
        if self.outcome is not None:
            return self.outcome(section, server_print, accept)
        q = self.hanging.get(section)
        if q is None or q.server_print != server_print:
            raise ApiError("failed", {"why": "stale"})
        del self.hanging[section]
        if self.ask is not None:
            self.ask.closed(section, "answered")
        return Answered(section=section, accepted=accept)


def owners() -> tuple[Owner, Owner, Owner]:
    """Владельцы, как их ставит сборка роли: `gw.rekey` (ключи линка), `gw.cfg` (аплинк, администратор, почта),
    `gw.keep` (копия настроек)."""
    return (Owner(("link",), "gw.rekey.Asker"), Owner(("uplink", "admin", "mail"), "gw.cfg.Asker"),
            Owner(("keep", "keep_dev", "keep_same"), "gw.keep.Asker"))


class QueueSeat:
    """Место `queue` сборки: чтение настоящей очереди событий ядра над базой стенда. База появляется внутри
    `stand(...)`, поэтому очередь ставится после сборки (`attach`); до того модуль её не читает (сборка не зовёт
    ничего)."""

    def __init__(self) -> None:
        self.queue: Queue | None = None

    def attach(self, st: Stand) -> Queue:
        """Очередь ядра над базой стенда; выпуск модуля — и в журнал стенда (сверка с каталогом), и в очередь.
        Повторная постановка (перезапуск) заменяет прежнюю очередь, а не добавляет вторую."""
        self.queue = Queue(st.kernel, clock=st.clock.clock, strict=True)
        log, queue = st.events, self.queue
        emit = type(log).emit.__get__(log)

        def teed(kind: str, variant: str = "", fields: Any = None, **kw: Any) -> tuple[int, ...]:
            emit(kind, variant, fields, **kw)
            return queue.emit(kind, variant, fields, **kw)
        log.emit = teed                                           # type: ignore[method-assign]
        return self.queue

    def recent(self, last: int, area: str = "", before: int = 0) -> tuple[Any, ...]:
        assert self.queue is not None, "очередь стенда читают до сборки"
        return self.queue.recent(last, area, before)


def ask_stand(tmp_path: str | Path, ows: tuple[Owner, ...] | None = None, *,
              clock: FakeClock | None = None) -> tuple[Stand, tuple[Owner, ...]]:
    """`gw.ask` своей сборкой над подставными владельцами (по умолчанию — три, как в сборке роли) и настоящей
    очередью событий ядра (`st.queue`)."""
    from awgbot.agent.gw.ask import build as ask_build
    ows = owners() if ows is None else ows
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    seat = QueueSeat()
    st = stand(ask_build.build, NAME, tmp_path, role="gateway", clock=clock,
               askers=bound(tuple(o.port for o in ows), "gw.ask.askers"), queue=seat)
    st.queue = seat.attach(st)                                    # type: ignore[attr-defined]
    st.seat = seat                                                # type: ignore[attr-defined]
    for o in ows:
        o.ask = st.api
    return st, ows


def deliver(st: Stand) -> int:
    """Бот шлюза доставил все ждущие события (исход доставки строк очереди). Ответ — сколько строк."""
    rows = st.queue.pending()                                     # type: ignore[attr-defined]
    return int(st.queue.settle("telegram", [r.seq for r in rows], "delivered"))   # type: ignore[attr-defined]


def rebuild(st: Stand, ows: tuple[Owner, ...]) -> Any:
    """Перезапуск процесса: модуль собран заново над той же базой (память прежнего исполнителя пропала), очередь
    событий — новый объект ядра над той же базой. Ответ — исполнитель новой сборки; владельцы зовут его."""
    from awgbot.agent.gw.ask import build as ask_build
    seat = QueueSeat()
    built = ask_build.build(st.base, askers=bound(tuple(o.port for o in ows), "gw.ask.askers"), queue=seat)
    seat.attach(st)
    for o in ows:
        o.ask = built.api
    return built


def events(st: Stand) -> list[tuple[str, dict[str, object]]]:
    """Выпущенные события модуля: имя и поля, по порядку."""
    return [(e.kind, dict(e.fields)) for e in st.events.emitted]


__all__ = ["CLOSED", "NAME", "Owner", "PENDING", "PRINT_A", "PRINT_B", "QueueSeat", "STEP", "ask_stand", "deliver",
           "events", "owners", "question", "rebuild", "what_of"]
