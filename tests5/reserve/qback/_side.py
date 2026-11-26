"""_side.py — стенд стороны кандидата своей линии в отъезде: настоящие ядро и движок автоматов, таблица `quorum_back`
с настоящим читателем фактов, держатель с настоящей машиной кандидата; сторона — над ними.

Сервер — пригласивший (линия `a`), его пользователи у второго сервера: клон — узел `b`. Подставные: своё слово о линии
(`rig.said`, `rig.proposed`, `rig.away`), канал конфигурации своих шлюзов (`say` и `alive` — по множеству живых слотов
`rig.live`), свой голосующий о клоне (`rig.voter`: взгляд, эпоха, факт — подъём факта не трогает, откат возвращает к
факту), диск с отказом по слову теста (`rig.disk_fail`). Соседи — игрушечные автоматы: `out` и журнал отдают проекции
из полей стенда (`rig.out`, `rig.jrn_e`), `back` принимает `quorum:back` (`rig.back_takes`; отказ — `rig.back_fail`),
кладёт тело в `rig.backs` и уходит из покоя (`rig.back`).

Исполнитель действия `GwSay` — настоящий метод сессии пары над подставной службой слотов: слова `qrel` ложатся в тот
же журнал (`rig.log`), что слова стороны. В нём по порядку: диск (сработавшие строки и данные строки на тот миг), входы
голосующего, слова шлюзам (с эпохой голосующего на тот миг), события автомату `quorum_back` (вид), событие возврату.
Швы стороны сверяют, что их зовут не из транзакции (`rig.seam`); там же — слово теста посреди вызова (`rig.hooks`).
После каждого события автомату стенд сверяет строку: обязательства шлюзов без решения не лежат.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, cast

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Event, GwSay, MachineSpec, Next, Row, Transition
from awgbot.agent.reserve.fsm.views import BackView, JrnView, OutView
from awgbot.agent.reserve.quorum import qback_table
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.quorum.qback_facts import QBackReader
from awgbot.agent.reserve.quorum.qback_machine import QBackMachine
from awgbot.agent.reserve.quorum.qback_model import QBackData
from awgbot.agent.reserve.quorum.qback_side import QBackSide
from awgbot.agent.reserve.quorum.qback_table import KEY
from awgbot.agent.reserve.quorum.sock_model import OwnSeen
from awgbot.agent.reserve.session.session import PairSession
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum import words as qw
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QTakeOk, QView
from tests5.kit import EventLog, FakeClock, kernel_db
from tests5.reserve.fsm._make import Data, initial      # его импорт разрешает кодеку датаклассы стенда
from tests5.reserve.qback._make import FORM, NOW

T = Timing()
IFACE = probe_iface("a", "r")
LOGGER = "awgbot.agent.reserve"
WIDE = ("a", "b", "a1", "a2", "a3")                      # три шлюза: своего голоса и одного шлюза на большинство мало


def mid(lo: float, hi: float) -> float:
    return (lo + hi) / 2


def qview(w: str, n: int | None = None, **kw: Any) -> QView:
    word: Any = QView(l="a", g=1, w=cast(Any, w), since=NOW, e=4, t="r", n=n)
    return cast(QView, replace(word, **kw))


def codes(caplog: Any) -> list[str]:
    """Коды строк журнала резерва по порядку."""
    return [str(r.args[0]) for r in caplog.records if r.name == LOGGER and isinstance(r.args, tuple) and r.args]


class Voter:
    """Свой голосующий о клоне: чтение `OwnSeenRead` и входы `OwnEpochs`."""

    def __init__(self, rig: "Rig") -> None:
        self._rig = rig
        self.there = True
        self.view = "uns"
        self.epoch = 4
        self.fact = 4

    def seen(self, name: str) -> OwnSeen | None:
        self._rig.asked.append(name)
        if not self.there or name != IFACE:
            return None
        return OwnSeen(name=IFACE, l="a", target="r", view=cast(Any, self.view), since=NOW, epoch=self.epoch,
                       last=None, blind_s=0.0)

    def _did(self, name: str, *what: Any) -> bool:
        self._rig.seam("voter." + str(what[0]))
        if not self.there or name != IFACE:
            return False
        self._rig.log.append(what)
        return True

    def epoch_in(self, name: str, e: int) -> bool:
        if not self._did(name, "epoch_in", e):
            return False
        self.fact = max(self.fact, e)
        self.epoch = max(self.epoch, self.fact)
        return True

    def raise_to(self, name: str, e: int) -> bool:
        if not self._did(name, "raise", e):
            return False
        self.epoch = max(self.epoch, e)
        return True

    def rollback(self, name: str) -> bool:
        if not self._did(name, "rollback"):
            return False
        self.epoch = self.fact
        return True

    def restart(self, name: str) -> bool:
        raise AssertionError("взгляд заново эта сторона не просит")

    def pause(self, l: str, seconds: float) -> bool:
        raise AssertionError("паузы у этой стороны нет")


class _Line:
    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def st_part(self) -> StQuo | None:
        self._rig.seam("line.st_part")
        return self._rig.said

    def proposed(self) -> MembersForm | None:
        self._rig.seam("line.proposed")
        return self._rig.proposed

    def away(self) -> bool:
        self._rig.seam("line.away")
        return self._rig.away


class _Gw:
    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def alive(self, slot: int) -> bool:
        self._rig.seam("gw.alive")
        return slot in self._rig.live

    def say(self, slot: int, word: Any) -> bool:
        self._rig.seam("gw.say")
        ok = slot in self._rig.live and self._rig.say_ok
        self._rig.log.append(("gw", slot, word, ok, self._rig.voter.epoch))
        return ok


class _Slots:
    """Служба слотов исполнителю `GwSay`: слово своему шлюзу — в тот же журнал стенда."""

    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def say(self, slot: int, kind: str, body: Any) -> bool:
        ok = slot in self._rig.live
        self._rig.log.append(("gw", slot, qw.decode(kind, body), ok, self._rig.voter.epoch))
        return ok


class _Disk:
    """Ядро для стороны: `to_disk` пишет в журнал стенда, что лежало в строке к этому мигу."""

    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def to_disk(self) -> None:
        if self._rig.disk_fail:
            raise OSError("DUMMY")
        self._rig.log.append(("disk", tuple(self._rig.rules()), self._rig.data()))
        self._rig.kernel.to_disk()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._rig.kernel, name)


@dataclass
class Rig:
    base: Path
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    first: QBackData
    live: set[int]
    first_state: str = "away"                            # состояние строки, пока её нет в базе
    mine: str | None = "a"                               # своя линия по строке пары; пары нет — `None`
    out: str = "away"
    back: str = "idle"
    jrn_e: int = 4
    said: StQuo | None = None
    proposed: MembersForm | None = None
    away: bool = True
    back_takes: bool = True
    back_fail: bool = False
    say_ok: bool = True
    disk_fail: bool = False
    fail: Callable[[Event], bool] | None = None
    hooks: dict[str, Callable[[], None]] = field(default_factory=dict)
    log: list[tuple[Any, ...]] = field(default_factory=list)
    sent: list[Event] = field(default_factory=list)
    backs: list[Any] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)       # интерфейсы, о которых спрашивали своего голосующего
    voter: Any = None
    line: Any = None
    gw_link: Any = None
    machine: Any = None
    engine: Any = None
    reader: Any = None
    side: Any = None
    answered: int = 0
    confirmed: int = 0

    # ── мир вокруг ───────────────────────────────────────────────────────────
    def quo(self, **kw: Any) -> StQuo:
        """Своё слово о кворуме: линия `a`, состав действующий, включён, цифры — умолчания."""
        return replace(StQuo(l="a", g=1, members=FORM.members, active=True, why=(), port=T.port, tm=T.digits()), **kw)

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    def seam(self, name: str) -> None:
        """Шов стороны позван: не из транзакции потока; слово теста посреди вызова."""
        ran: list[int] = []
        self.kernel.after_commit(lambda: ran.append(1))  # сразу исполняется только вне транзакции потока
        assert ran, f"шов {name} позван из транзакции"
        hook = self.hooks.get(name)
        if hook is not None:
            hook()

    def home(self, epoch: int | None = None) -> None:
        """Возврат состоялся: отъезда нет, эпоха своего журнала — названная."""
        self.out, self.away, self.back = "home", False, "idle"
        if epoch is not None:
            self.jrn_e = epoch

    def whole(self, *where: Any) -> None:
        """Обязательства шлюзов пишутся и снимаются только вместе с решением."""
        d = self.data()
        assert d.took is None or d.taking is not None, where

    # ── чтения ───────────────────────────────────────────────────────────────
    def data(self) -> QBackData:
        d = self.engine.row(KEY).data
        assert isinstance(d, QBackData)
        return d

    def state(self) -> str:
        return str(self.engine.row(KEY).state)

    def rules(self) -> list[str]:
        """Сработавшие строки таблицы автомата по порядку (номера без имени автомата)."""
        rows = self.kernel.conn().execute("SELECT rule FROM rsv_trace WHERE machine = ? ORDER BY n", (KEY,))
        return [str(r[0]).rsplit(".", 1)[-1] for r in rows if r[0]]

    def waiting(self) -> int:
        """Сколько действий автомата ждёт в очереди."""
        rows = self.kernel.conn().execute("SELECT count(*) FROM rsv_effect WHERE state = 'wait'")
        return int(rows.fetchone()[0])

    def gw(self, kind: str, since: int = 0) -> list[tuple[int, Any]]:
        """Слова названного вида, ушедшие своим шлюзам, по порядку: (слот, слово); `since` — с места журнала."""
        return [(x[1], x[2]) for x in self.log[since:] if x[0] == "gw" and x[3] and x[2].KIND == kind]

    def at(self, *head: Any) -> int:
        """Место первой записи журнала стенда с таким началом; нет её — отказ."""
        return next(i for i, x in enumerate(self.log) if x[:len(head)] == head)

    def has(self, *head: Any, since: int = 0) -> bool:
        return any(x[:len(head)] == head for x in self.log[since:])

    def steps(self, kind: type) -> list[Event]:
        """События такта машины с шагом названного вида, отданные автомату."""
        return [ev for ev in self.sent if isinstance(getattr(ev.body, "step", None), kind)]

    # ── шаги ─────────────────────────────────────────────────────────────────
    def send(self, kind: str, body: object = None) -> str:
        """Событие автомату мимо стороны."""
        return str(self.engine.send(KEY, Event(kind, body))).rsplit(".", 1)[-1]

    def pump(self) -> None:
        """Такты движка, пока очередь не пуста: поставленные действия автомата исполняются."""
        for _ in range(8):
            self.engine.tick()
            if not self.waiting():
                break
        self.whole("pump")

    def answer(self, says: dict[int, str] | None = None) -> None:
        """Шлюзы отвечают на круги опроса, на которые ещё не отвечали: взглядом по слоту (не назван — «не вижу»,
        пусто — молчит)."""
        asks = self.gw("qask")
        while self.answered < len(asks):
            slot, word = asks[self.answered]
            self.answered += 1
            w = (says or {}).get(slot, "uns")
            if w:
                self.side.gw_word(slot, qview(w, n=word.n, e=word.e))
            asks = self.gw("qask")

    def confirm(self, only: tuple[int, ...] | None = None) -> None:
        """Шлюзы подтверждают «забираю», на которые ещё не отвечали (`only` — только эти слоты)."""
        takes = self.gw("qtake")
        fresh, self.confirmed = takes[self.confirmed:], len(takes)
        for slot, word in fresh:
            if only is None or slot in only:
                self.side.gw_word(slot, QTakeOk(l="a", e=word.e, n=word.n))

    def run(self, seconds: float, *, says: dict[int, str] | None = None,
            until: Callable[[], bool] | None = None, tick: bool = False) -> bool:
        """Секунда за секундой: оборот стороны (либо её такт), затем ответы шлюзов; `until` — до события."""
        for _ in range(int(seconds)):
            self.shift(1)
            if tick:
                self.side.tick()
            else:
                self.side.due()
            self.answer(says)
            if until is not None and until():
                return True
        return False

    def decide(self, says: dict[int, str] | None = None) -> "Rig":
        """Окна «нет» вышли: решение записано, шлюзам ушло «забираю»."""
        assert self.run(T.hold_s + 5, says=says, until=lambda: bool(self.gw("qtake"))), self.rules()
        return self

    def opened(self) -> "Rig":
        """Решение принято и подтверждено: событие возврату ушло."""
        self.decide().confirm()
        assert self.rules()[-1] == "B06t", self.rules()
        return self

    def restart(self) -> "Rig":
        """Процесс перезапущен: новые движок, машина и сторона над той же базой; голосующий — на своём факте."""
        self.voter.epoch = self.voter.fact
        _assemble(self)
        return self


def _toy(key: str) -> MachineSpec[object]:
    """Игрушечный сосед: строка есть, переходов нет — нужна только его проекция."""

    def facts(cur: sqlite3.Cursor) -> object:
        return {}

    name: Any = key
    return MachineSpec(key=name, states=("idle",), events=(), table=(), facts=facts, initial=initial(key, "idle"),
                       data=Data)


def _back(rig: Rig) -> MachineSpec[object]:
    """Игрушечный возврат: берёт событие кворума (если стенд велел), кладёт его тело в журнал и уходит из покоя."""

    def takes(row: Row, ev: Event, f: object) -> bool:
        return rig.back_takes

    def launch(row: Row, ev: Event, f: object) -> Next:
        if rig.back_fail:
            raise RuntimeError("DUMMY")
        rig.backs.append(ev.body)
        rig.log.append(("back", ev.body))
        rig.back = "asking"
        assert isinstance(row.data, Data)
        return Next(row=replace(row, data=replace(row.data, n=row.data.n + 1)))

    def facts(cur: sqlite3.Cursor) -> object:
        return {}

    return MachineSpec(key="back", states=("idle",), events=("quorum:back",),
                       table=(Transition("back.X1", (), "quorum:back", takes, launch),), facts=facts,
                       initial=initial("back", "idle"), data=Data)


def _assemble(rig: Rig) -> None:
    rig.machine = QBackMachine(mid)
    engine: Any = Machines(rig.kernel, rig.clock.clock, rig.events, lambda: "boot-1", monotonic=rig.clock.monotonic)
    send = engine.send

    def sending(machine: str, event: Event, *, cur: sqlite3.Cursor | None = None) -> str:
        if machine == KEY:
            rig.sent.append(event)
            rig.log.append(("event", event.kind))
        if rig.fail is not None and rig.fail(event):
            raise RuntimeError("DUMMY")
        rule = cast(str, send(machine, event, cur=cur))
        if machine == KEY:
            rig.whole(event.kind, rule)
        return rule

    def side_of(cur: sqlite3.Cursor | None = None) -> Any:
        return rig.mine

    rig.reader = QBackReader(engine, side_of, own=rig.voter.seen, mem=rig.machine)
    spec = qback_table.spec(rig.reader, rig.clock.clock)

    def first() -> Row:
        return replace(spec.initial(), state=rig.first_state, data=rig.first)

    def out_view(row: Row) -> OutView:
        return OutView(state=cast(Any, rig.out), step="", episode="", epoch=0, since=None, due=None, kind=None,
                       why=None, tg_checked=False)

    def back_view(row: Row) -> BackView:
        return BackView(state=cast(Any, rig.back), episode="", relay_until=None, forced=False, why=None,
                        can_return=False, hold_until=None)

    def jrn_view(row: Row) -> JrnView:
        return JrnView(role="following", epoch=rig.jrn_e, holder="peer", fence=(), applied=0, acked=0, capture=True)

    engine.register(replace(spec, initial=first), view=qback_table.view)
    engine.register(_toy("out"), view=out_view)
    engine.register(_back(rig), view=back_view)
    engine.register(_toy("jrn_meta"), view=jrn_view)
    # слово своему шлюзу — тем же кодом, что в продукте: одна попытка без канала закрывает действие
    carrier = SimpleNamespace(_guest=None, _c=SimpleNamespace(slots=_Slots(rig)))
    gw_say: Any = PairSession.gw_say
    engine.executor(GwSay, lambda effect, key: gw_say(carrier, effect, key))
    engine.start()
    engine.send = sending                                # события самого старта движка тесту не нужны
    rig.engine = engine
    rig.side = QBackSide(engine, cast(Kernel, _Disk(rig)), rig.clock.clock, rig.clock.monotonic, rig.reader,
                         rig.machine, rig.line, rig.gw_link, rig.voter.seen, rig.voter)


def make(tmp_path: Path, *, data: QBackData | None = None, live: tuple[int, ...] = (1, 2),
         members: tuple[str, ...] = FORM.members, state: str = "away") -> Rig:
    """Пригласивший сервер пары (линия `a`) в отъезде: кворум своей линии включён, каналы своих шлюзов живы, свой
    голосующий клон не видит. Строка автомата уже знает об отъезде (`state` — иное начальное состояние)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    kernel = kernel_db(tmp_path / "qback.db")
    with kernel.tx(immediate=True) as cur:
        for table in fsm_store.TABLES:
            for statement in table.statements:
                cur.execute(statement)
    rig = Rig(base=tmp_path, kernel=kernel, clock=FakeClock(), events=EventLog("reserve", kernel=kernel),
              first=data if data is not None else QBackData(), live=set(live), first_state=state)
    rig.said = rig.quo(members=members)
    rig.voter, rig.line, rig.gw_link = Voter(rig), _Line(rig), _Gw(rig)
    _assemble(rig)
    return rig


__all__ = ["IFACE", "LOGGER", "Rig", "T", "Voter", "WIDE", "codes", "make", "mid", "qview"]
