"""Как тесты поднимают модули `notify.eventq` и `notify.mail` — все догадки о том, чего договор не называет.

`notify.eventq` читает очередь ядра (`kernel.events.Events`), а не подставной журнал: события в тестах
выпускаются настоящей очередью процесса по каталогу поставки (строгий режим), модуль отдаёт их
подписчикам. Поэтому стенд очереди здесь свой (`tests5.kit.stand` кладёт в `Base.events` журнал
`EventLog`, чтений очереди у него нет).

Сборка — по докстрокам `build.py` модулей:
- `notify.eventq.build.build(base, *, queue, mailer, presence, dialog, identity)`; `queue` — очередь процесса
  (`kernel.events.Queue`: `Base` её чтений не несёт); почтальона (`Queue.mail_by(…, text=…)`), положение
  интерфейса (`own_channel_by`) и повод ожидания «коммит `identity`» (`Queue.wake_on`) называет очереди сам
  модуль шагом старта `notify.eventq.channel`;
- исполнения портов: `notify.eventq.serves.Always()` (сервер: свой канал есть всегда),
  `notify.mail.serves.Mailer(mail_api, egress, words)`,
  `notify.mail.serves.Always()`;
- `notify.mail.build.build(base, *, net, egress, words, copies)`: сеть почты — по протоколу `notify/mail/_net.Net`
  (`FakeNet` ниже: вход, отправка, чтение непрочитанного; отказ — `_net.NetError`), слова писем — поставщик по
  протоколу `notify/mail/_words.Words` (`FakeWords` ниже), `copies` — каталог резервных копий (вложения).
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
from awgbot.agent.notify.eventq import needs as eventq_needs
from awgbot.agent.notify.mail import needs as mail_needs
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
    """Подставной `identity` по договору: участники по номерам и администратор. Меняется по ходу
    теста (`seen(...)` — отметка «диалог открыт»)."""

    def __init__(self) -> None:
        self.fake = fake(identity_api.Api)
        self.by_id: dict[int, Participant] = {}
        self.admin: Participant | None = None
        self.fake.answer_with("get", lambda participant: self.by_id[participant])
        self.fake.answer_with("admin", lambda: self.admin)

        def of_binding(provider: str, subject: str) -> Participant | None:
            for p in self.by_id.values():
                if any(b.subject == subject for b in p.bindings):
                    return p
            return None
        self.fake.answer_with("of_binding", of_binding)

    def add(self, p: Participant, *, admin: bool = False) -> Participant:
        self.by_id[p.id] = p
        if admin:
            self.admin = p
        return p


# ── порты ────────────────────────────────────────────────────────────────────

class Presence:
    """Положение интерфейса установки (порт `notify.eventq.Presence`) — по слову теста."""

    def __init__(self, own: bool = True) -> None:
        self.is_own = own

    def own(self) -> bool:
        return self.is_own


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
    sent: list[tuple[str, str]] = field(default_factory=list)

    def alert(self, text: str, queued_at: str) -> bool:
        self.sent.append((text, queued_at))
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
    def conf(self) -> Any:
        """Настройки модуля (`DictConf`): `change(key, value)` — правка мимо модуля."""
        return self.base.conf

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


def queue_stand(tmp_path: Path, *, role: str = "server", presence: Presence | None = None,
                dialog: Dialog | None = None, letters: Letters | None = None, people: People | None = None,
                start: bool = True, clock: FakeClock | None = None, settings: dict[str, object] | None = None,
                tz: str = "Europe/Moscow", foreign: Sequence[str] = (), sources: Any = None) -> QueueStand:
    """`settings` — значения объявлений модуля (тихие часы), `tz` — пояс показа установки (`Conf.tz`); `foreign` —
    модули роли шлюза, чьи записи сервер принимает от шлюза (`build(…, foreign=…)`); `sources` — исполнение порта
    имени шлюза-источника (`needs.Sources`; нет — место не названо сборке)."""
    from awgbot.agent.notify.eventq import build as eventq_build
    clock = clock or FakeClock()
    kernel = kernel_db(Path(tmp_path) / "agent.db", (module_def("notify.eventq"),))
    queue = Queue(kernel, clock=clock.clock, strict=True, owner="notify.eventq")
    from awgbot.agent.notify.eventq import model as eventq_model
    conf = DictConf(tuple(eventq_model.SETTINGS), settings, tz=tz)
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
                               dialog=bound(dialog, "notify.eventq.dialog"), identity=people.fake,
                               foreign=foreign,
                               sources=None if sources is None else bound(sources, "notify.eventq.sources"))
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


def NetFail(why: Any, said: str) -> Exception:
    """Отказ сети почты так, как его поднимает `notify/mail/_net.py`: код причины (`CheckWhy`) и ответ сервера."""
    from awgbot.agent.notify.mail._net import NetError
    return NetError(why, said)


class FakeNet:
    """Сеть почты модуля по протоколу `notify/mail/_net.Net` без сети: записывает вызовы; `fail` — отказ
    следующих вызовов (`NetError`), `letters` — непрочитанные письма ящика (тема, отправитель).
    `check(box)` — вход по IMAP и SMTP; `send(box, to, subject, body, files)` — `files` — (имя, содержимое);
    `unread(box, limit)` — непрочитанные, каждое помечено прочитанным."""

    def __init__(self) -> None:
        self.calls: list[NetCall] = []
        self.fail: BaseException | None = None
        self.letters: list[tuple[str, str]] = []

    def _do(self, op: str, **args: Any) -> None:
        self.calls.append(NetCall(op, args))
        if self.fail is not None:
            raise self.fail

    def check(self, box: Any) -> None:
        self._do("check", box=box)

    def send(self, box: Any, to: str, subject: str, body: str, files: Sequence[tuple[str, bytes]]) -> None:
        self._do("send", box=box, to=to, subject=subject, body=body, files=tuple(files))

    def unread(self, box: Any, limit: int) -> list[tuple[str, str]]:
        self._do("unread", box=box, limit=limit)
        got, self.letters = self.letters[:limit], self.letters[limit:]
        return got

    def ops(self) -> list[str]:
        return [c.op for c in self.calls]

    def sent(self) -> list[Mapping[str, Any]]:
        return [c.args for c in self.calls if c.op == "send"]


class FakeWords:
    """Поставщик слов писем по протоколу `notify/mail/_words.Words`: слова — метки того, что модуль ему
    передал (слов у агента нет — тест проверяет, что модуль передал поставщику и что ушло письмом)."""

    def probe_letter(self) -> tuple[str, str]:
        return "DUMMY-probe-subject", "DUMMY-probe-body"

    def alert_subject(self) -> str:
        return "DUMMY-subject"

    def alert_body(self, text: str, queued_at: str) -> str:
        return f"{text}\n[queued_at={queued_at}]"


class Egress:
    """Порт `notify.mail.Egress` — по слову теста."""

    def __init__(self, ready: bool = True) -> None:
        self.is_ready = ready
        self.asked = 0

    def ready(self) -> bool:
        self.asked += 1
        return self.is_ready


def mail_stand(tmp_path: Path, *, net: FakeNet | None = None, egress: Egress | None = None, role: str = "server",
               settings: dict[str, object] | None = None, copies: Path | None = None) -> Any:
    """Модуль `notify.mail` его сборкой; `st.egress_place` и `st.words` — то, что сборка отдаёт и почтальону
    очереди (`mailer_of`)."""
    from awgbot.agent.notify.mail import build as mail_build
    from tests5.kit import stand
    place: Bind[Any] = bound(egress or Egress(), "notify.mail.egress")
    words = FakeWords()
    st = stand(mail_build.build, "notify.mail", tmp_path, role=role, settings=settings,   # type: ignore[arg-type]
               net=net or FakeNet(), egress=place, words=words, copies=copies)
    st.egress_place = place                               # type: ignore[attr-defined]
    st.words = words                                      # type: ignore[attr-defined]
    return st


def mailer_of(st: Any) -> eventq_needs.Mailer:
    """Исполнение порта `notify.eventq.Mailer` модулем почты (`mail/serves.py::Mailer`) — как его ставит сборка."""
    from awgbot.agent.notify.mail import serves as mail_serves
    made: eventq_needs.Mailer = mail_serves.Mailer(st.api, st.egress_place, st.words)
    return made


def mail_always() -> mail_needs.Egress:
    from awgbot.agent.notify.mail import serves as mail_serves
    made: mail_needs.Egress = mail_serves.Always()
    return made


def eventq_always() -> eventq_needs.Presence:
    from awgbot.agent.notify.eventq import serves as eventq_serves
    made: eventq_needs.Presence = eventq_serves.Always()
    return made


__all__ = ["ADAPTER", "BOT", "CLI", "CHANNEL_STEP", "Dialog", "Egress", "FakeNet", "FakeWords", "Letters", "NUMBER",
           "NetFail", "OTHER_ADAPTER", "People", "Presence", "QueueStand", "binding", "channel_step",
           "eventq_always", "mail_always", "mail_stand", "mailer_of", "participant", "queue_stand"]
