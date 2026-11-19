"""Как тесты поднимают модуль `gw.ask` — все догадки о том, чего договор не называет, в одном месте.

Что из договора (`gw/ask/{api,model}.py`): пять операций (`questions`, `answer`, `asked`, `closed`, `announce`),
порт `Asker` владельцев вопросов (`sections`, `pending`, `answer`), порядок очереди `ORDER`, шаг старта
`gw.ask.announce` (после подъёма сокета), события `evt_gateway_question_pending` и `evt_gateway_question_closed`
(владелец в каталоге — `agent.gw.ask`); своих данных у модуля нет.

Догадки (на стыке правится только этот файл):
1. `gw/ask/build.py::build(base, *, askers: Bind[tuple[Asker, ...]]) -> Built[Api]` — место порта владельцев одним
   перечнем, как у прочих портов «много исполнителей» (`users.dependents`, `slots.riders`); перечень берётся при
   вызове, не при сборке.
2. Шаг старта `gw.ask.announce` зовёт `announce()` без `again` и объявлен с `after_listen=True`.
3. «Очередь ещё не говорит» о вопросе — модуль знает это в своём процессе по тому, что сам выпустил (`asked`,
   `announce`) и закрыл (`closed`): подставная очередь стенда (`EventLog`) состояния не держит.
4. Отказы владельца (`failed{why: stale}`, `busy{why: applying}`, `failed{why: NotApplied, …}`) модуль отдаёт
   клиенту как есть.

`Owner` — подставной владелец вопросов: по протоколу `Asker` (вызов не по подписи — провал теста), со своим
состоянием «что висит»; ответ на висящий вопрос с тем же отпечатком снимает вопрос и зовёт `gw.ask.closed`
(как обещает договор `answer`: событие закрытия зовёт владелец).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from awgbot.agent.gw.ask import api as ask_api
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
    return Question(section=section, server_print=server_print, what=what_of(section))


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
        self.script = fake(ask_api.Asker, name or "gw.ask.Asker/" + ",".join(sections))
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


def ask_stand(tmp_path: str | Path, ows: tuple[Owner, ...] | None = None, *,
              clock: FakeClock | None = None) -> tuple[Stand, tuple[Owner, ...]]:
    """`gw.ask` своей сборкой над подставными владельцами (по умолчанию — три, как в сборке роли)."""
    from awgbot.agent.gw.ask import build as ask_build
    ows = owners() if ows is None else ows
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(ask_build.build, NAME, tmp_path, role="gateway", clock=clock,
               askers=bound(tuple(o.port for o in ows), "gw.ask.askers"))
    for o in ows:
        o.ask = st.api
    return st, ows


def events(st: Stand) -> list[tuple[str, dict[str, object]]]:
    """Выпущенные события модуля: имя и поля, по порядку."""
    return [(e.kind, dict(e.fields)) for e in st.events.emitted]


__all__ = ["CLOSED", "NAME", "Owner", "PENDING", "PRINT_A", "PRINT_B", "STEP", "ask_stand", "events", "owners",
           "question", "what_of"]
