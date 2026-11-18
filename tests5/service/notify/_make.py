"""Как тесты поднимают модули `notify.eventq` и `notify.mail` — все догадки о том, чего договор не называет.

`notify.eventq` читает очередь ядра (`kernel.events.Events`), а не подставной журнал: события в тестах
выпускаются настоящей очередью процесса по каталогу поставки (строгий режим), модуль отдаёт их
подписчикам. Поэтому стенд очереди здесь свой (`tests5.kit.stand` кладёт в `Base.events` журнал
`EventLog`, чтений очереди у него нет).

Догадки (на стыке правится только этот файл):
- `notify.eventq.build.build(base, *, queue, mailer, presence, dialog, identity)` — набросок `roles.server`
  (`service.md` §1.4) называет `mailer`, `presence`, `dialog`, `identity`; откуда модуль берёт очередь
  процесса, договор не говорит (`Base` её чтений не несёт) — догадка: аргумент `queue`;
- почтальона и простую форму события для письма очереди называет модуль (`Queue.mail_by(…, text=…)`)
  своим шагом старта `notify.eventq.channel` вместе с положением интерфейса (`own_channel_by`); повод
  ожидания «коммит `identity`» (`Queue.wake_on(("identity",))`) называет вход процесса — здесь `entry()`;
- исполнения портов: `notify.eventq.serves.Always()` (сервер: свой канал есть всегда),
  `notify.eventq.serves.NoMail()`, `notify.mail.serves.Mailer(mail_api)`, `notify.mail.serves.Always()`;
- `notify.mail.build.build(base, *, net, egress)`; сеть почты — `FakeNet` ниже (форма закрытой части
  `_net.py` договором не названа: догадка по смыслу — вход, отправка, чтение непрочитанного, ответ).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Binding, Participant
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Queue
from awgbot.agent.kernel.wiring import Base, Bind, Built, Start
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.roles import SERVER_ORDER
from tests5.kit import DictConf, FakeClock, ManualSched, bound, fake, kernel_db, module_def

CHANNEL_STEP = "notify.eventq.channel"
BOT = "adapter:telegram"                     # актор цикла интерфейса
CLI = "cli:root"
NUMBER = 7000000001                          # номер нынешнего бота установки
ADAPTER = f"telegram:{NUMBER}"
OTHER_ADAPTER = "telegram:7000000002"


# ── участники ────────────────────────────────────────────────────────────────

def binding(subject: str, seen_by: str | None) -> Binding:
    from typing import cast

    from awgbot.proto.types import Moment
    at = cast(Moment, "2026-01-15T12:00:00+03:00")
    return Binding(provider="telegram", subject=subject, label="", handle="",
                   seen_at=at if seen_by else None, seen_by=seen_by, created_at=at)


def participant(pid: int, *seen: str | None, roles: Sequence[str] = ("user",)) -> Participant:
    """Участник с привязками Telegram; `seen` — отметка «кому писал» каждой привязки."""
    binds = [binding(str(100200300 + pid * 10 + i), s) for i, s in enumerate(seen)]
    return Participant(id=pid, name="", roles=list(roles), bindings=binds,   # type: ignore[arg-type]
                       chat=binds[0] if binds else None)


class People:
    """Подставной `identity` по договору: участники по номерам, администратор и администратор второго
    сервера. Меняется по ходу теста (`seen(...)` — отметка «диалог открыт»)."""

    def __init__(self) -> None:
        self.fake = fake(identity_api.Api)
        self.by_id: dict[int, Participant] = {}
        self.admin: Participant | None = None
        self.peer_admin: Participant | None = None
        self.fake.answer_with("get", lambda participant: self.by_id[participant])
        self.fake.answer_with("admin", lambda: self.admin)
        self.fake.answer_with("peer_admin", lambda: self.peer_admin)

        def of_binding(provider: str, subject: str) -> Participant | None:
            for p in self.by_id.values():
                if any(b.subject == subject for b in p.bindings):
                    return p
            return None
        self.fake.answer_with("of_binding", of_binding)

    def add(self, p: Participant, *, admin: bool = False, peer_admin: bool = False) -> Participant:
        self.by_id[p.id] = p
        if admin:
            self.admin = p
        if peer_admin:
            self.peer_admin = p
        return p


# ── порты ────────────────────────────────────────────────────────────────────

class Presence:
    """Положение интерфейса установки (порт `notify.eventq.Presence`) — по слову теста."""

    def __init__(self, own: bool = True, absent: bool = False) -> None:
        self.is_own = own
        self.is_absent = absent

    def own(self) -> bool:
        return self.is_own

    def absent(self) -> bool:
        return self.is_absent


class Dialog:
    """Нынешний адаптер интерфейса (порт `notify.eventq.Dialog`)."""

    def __init__(self, adapter: str | None = ADAPTER) -> None:
        self.now = adapter

    def adapter(self) -> str | None:
        return self.now


@dataclass
class Letters:
    """Почтальон очереди (порт `notify.eventq.Mailer`): записывает письма, отвечает «ушло» по слову теста."""
    ok: bool = True
    sent: list[tuple[str, str, bool]] = field(default_factory=list)

    def alert(self, text: str, queued_at: str, nobot: bool) -> bool:
        self.sent.append((text, queued_at, nobot))
        return self.ok


# ── стенд очереди ────────────────────────────────────────────────────────────

@dataclass
class QueueStand:
    built: Built[Any]
    base: Base
    kernel: Kernel
    queue: Queue
    clock: FakeClock
    people: People
    presence: Presence
    dialog: Dialog
    letters: Letters
    _actor: list[str | None]

    @property
    def api(self) -> Any:
        return self.built.api

    @property
    def emit(self) -> Any:
        """Выпуск события модулем-владельцем: тот же `Emitter`, что получает модуль в `Base.events`."""
        return self.queue.emitter.emit

    def act_as(self, actor: str | None) -> None:
        self._actor[0] = actor

    def start(self) -> None:
        for step in self.built.starts:
            step.run()

    def escalate(self) -> int:
        """Такт ядра `kernel.events_escalate`: письма по сроку и снятие вышедших по сроку."""
        return self.queue.escalate()

    def seqs(self, channel: str = "telegram", **kw: Any) -> list[int]:
        return [e.seq for e in self.api.waiting(channel, **kw)]


def entry(queue: Queue) -> None:
    """Что очереди называет вход процесса (`agent/main.py`): повод ожидания — коммит `identity`."""
    queue.wake_on(("identity",))


def queue_stand(tmp_path: Path, *, role: str = "server", presence: Presence | None = None,
                dialog: Dialog | None = None, letters: Letters | None = None, people: People | None = None,
                start: bool = True, clock: FakeClock | None = None) -> QueueStand:
    from awgbot.agent.notify.eventq import build as eventq_build
    clock = clock or FakeClock()
    kernel = kernel_db(Path(tmp_path) / "agent.db", (module_def("notify.eventq"),))
    queue = Queue(kernel, clock=clock.clock, strict=True, owner="notify.eventq")
    entry(queue)
    from awgbot.agent.notify.eventq import model as eventq_model
    conf = DictConf(tuple(eventq_model.SETTINGS))
    sched = ManualSched("notify.eventq", role=role, order=SERVER_ORDER)
    actor: list[str | None] = [BOT]
    base = Base(role=role, kernel=kernel, clock=clock.clock, events=queue.emitter, conf=conf,   # type: ignore[arg-type]
                timer=sched.timer(), actor=lambda: actor[0], strict=True)
    presence = presence or Presence()
    dialog = dialog or Dialog()
    letters = letters or Letters()
    people = people or People()
    mailer: Bind[Any] = bound(letters, "notify.eventq.mailer")
    built = eventq_build.build(base, queue=queue, mailer=mailer, presence=bound(presence, "notify.eventq.presence"),
                               dialog=bound(dialog, "notify.eventq.dialog"), identity=people.fake)
    assert isinstance(built, Built) and built.name == "notify.eventq", "сборка notify.eventq отдала не свой Built"
    st = QueueStand(built, base, kernel, queue, clock, people, presence, dialog, letters, actor)
    if start:
        st.start()
    return st


def channel_step(st: QueueStand) -> Start:
    found = [s for s in st.built.starts if s.name == CHANNEL_STEP]
    assert found, f"у модуля нет шага старта {CHANNEL_STEP}"
    return found[0]


# ── почта ────────────────────────────────────────────────────────────────────

@dataclass
class NetCall:
    op: str
    args: Mapping[str, Any]


class NetFail(OSError):
    """Отказ сети почты так, как его подняла бы закрытая часть `_net.py`: код причины (`CheckWhy`) и ответ сервера."""

    def __init__(self, why: str, said: str) -> None:
        super().__init__(said)
        self.why = why
        self.said = said


class FakeNet:
    """Сеть почты модуля (`notify/mail/_net.py`) без сети: записывает вызовы; `fail` — отказ следующих
    вызовов (`NetFail`), `letters` — непрочитанные письма ящика.

    Догадка о форме (договор её не называет): `login(draft)` — вход по IMAP и SMTP; `send(draft, to,
    subject, body, files)`; `unread(draft, limit)` → `[(тема, отправитель)]`, помечает прочитанными;
    `reply(draft, to, subject, body)`."""

    def __init__(self) -> None:
        self.calls: list[NetCall] = []
        self.fail: NetFail | None = None
        self.letters: list[tuple[str, str]] = []

    def _do(self, op: str, **args: Any) -> None:
        self.calls.append(NetCall(op, args))
        if self.fail is not None:
            raise self.fail

    def login(self, draft: Any) -> None:
        self._do("login", draft=draft)

    def send(self, draft: Any, to: str, subject: str, body: str, files: Sequence[str]) -> None:
        self._do("send", draft=draft, to=to, subject=subject, body=body, files=tuple(files))

    def unread(self, draft: Any, limit: int) -> list[tuple[str, str]]:
        self._do("unread", draft=draft, limit=limit)
        got, self.letters = self.letters[:limit], self.letters[limit:]
        return got

    def reply(self, draft: Any, to: str, subject: str, body: str) -> None:
        self._do("reply", draft=draft, to=to, subject=subject, body=body)

    def ops(self) -> list[str]:
        return [c.op for c in self.calls]

    def sent(self) -> list[Mapping[str, Any]]:
        return [c.args for c in self.calls if c.op == "send"]


class Egress:
    """Порт `notify.mail.Egress` — по слову теста."""

    def __init__(self, ready: bool = True) -> None:
        self.is_ready = ready
        self.asked = 0

    def ready(self) -> bool:
        self.asked += 1
        return self.is_ready


def mail_stand(tmp_path: Path, *, net: FakeNet | None = None, egress: Egress | None = None, role: str = "server",
               settings: dict[str, object] | None = None) -> Any:
    from awgbot.agent.notify.mail import build as mail_build
    from tests5.kit import stand
    return stand(mail_build.build, "notify.mail", tmp_path, role=role, settings=settings,   # type: ignore[arg-type]
                 net=net or FakeNet(), egress=bound(egress or Egress(), "notify.mail.egress"))


def mailer_of(mail: Any) -> eventq_api.Mailer:
    """Исполнение порта `notify.eventq.Mailer` модулем почты (`mail/serves.py::Mailer`)."""
    from awgbot.agent.notify.mail import serves as mail_serves
    made: eventq_api.Mailer = mail_serves.Mailer(mail)
    return made


def mail_always() -> mail_api.Egress:
    from awgbot.agent.notify.mail import serves as mail_serves
    made: mail_api.Egress = mail_serves.Always()
    return made


def eventq_always() -> eventq_api.Presence:
    from awgbot.agent.notify.eventq import serves as eventq_serves
    made: eventq_api.Presence = eventq_serves.Always()
    return made


def eventq_nomail() -> eventq_api.Mailer:
    from awgbot.agent.notify.eventq import serves as eventq_serves
    made: eventq_api.Mailer = eventq_serves.NoMail()
    return made


__all__ = ["ADAPTER", "BOT", "CLI", "CHANNEL_STEP", "Dialog", "Egress", "FakeNet", "Letters", "NUMBER", "NetFail",
           "OTHER_ADAPTER", "People", "Presence", "QueueStand", "binding", "channel_step", "entry",
           "eventq_always", "eventq_nomail", "mail_always", "mail_stand", "mailer_of", "participant", "queue_stand"]
