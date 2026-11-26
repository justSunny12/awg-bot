"""_side.py — стенд стороны кандидата в памяти: настоящие движок автоматов, таблица `quorum_cand` с настоящим
читателем фактов, держатель с настоящей машиной кандидата и `OwnEye`; сторона — над ними.

Подставные: сессия пары (`say` — журнал и ответ `rig.linked`), гостевой канал (`say` и `alive` — по множеству живых
слотов `rig.live`; `rig.hook` зовётся в опросе живости), свой голосующий о её линии (`rig.voter`: взгляд, эпоха, факт —
подъём факта не трогает, откат возвращает к факту), диск с отказом по слову теста (`rig.disk_fail`). Проекции соседей —
игрушечные автоматы из полей стенда. Часы стены и монотонные двигаются вместе (`rig.shift`).

Исполнители действий автомата — настоящего поведения: `GwSay` — метод сессии пары над подставным гостевым каналом,
`PairSay` — по договору действия (одна попытка без сессии — исход «не ушло»). Действия исполняет такт движка
(`rig.pump`). Всё, что видно снаружи, ложится в один журнал по порядку (`rig.log`): диск (сработавшие строки и данные
строки на тот миг), входы голосующего, слова шлюзам (с эпохой голосующего на тот миг) и второй стороне, события
автомату `quorum_cand` (вид), вход процесса открытия и его уборка у подставного `Take` (номер открытия, чем открывают,
номера точек, порог — без значений: сам вход — `rig.inputs`). События, отданные автомату, — ещё и телами в `rig.sent`;
отказ события по слову теста — `rig.fail`. После каждого события автомату стенд сверяет строку: обязательства шлюзов
без решения не лежат.

Ключи её линии у этого сервера — поле стенда (`rig.keys`, пакет — `rig.pkg`): одни и те же входу процесса и снимку
фактов.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, cast

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.quorum import model as qm
from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Event, GwSay, PairSay, Row
from awgbot.agent.reserve.fsm.views import InView, PeerAdminView, SessionView
from awgbot.agent.reserve.model import ASK_S
from awgbot.agent.reserve.package.model import PkgIn
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.pair.store.model import Peer
from awgbot.agent.reserve.quorum import cand_table
from awgbot.agent.reserve.quorum.cand_blind import OwnEye
from awgbot.agent.reserve.quorum.cand_exec import CandExec
from awgbot.agent.reserve.quorum.cand_facts import CandReader
from awgbot.agent.reserve.quorum.cand_machine import CandMachine
from awgbot.agent.reserve.quorum.cand_model import CandData, PeerKeys, PeerQ
from awgbot.agent.reserve.quorum.cand_side import CandSide
from awgbot.agent.reserve.quorum.cand_table import KEY
from awgbot.agent.reserve.quorum.lead_facts import own_timing
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.quorum.sock_model import OwnSeen
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.reserve.session.session import PairSession
from awgbot.agent.reserve.take.api import Take
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.words import QView
from tests5.kit import DictConf, EventLog, FakeClock, fake, kernel_db
from tests5.reserve.pair_keys._make import LINK
from tests5.reserve.qcand._facts import ACCEPTER
from tests5.reserve.qcand._make import FORM, NOW, inn
from tests5.reserve.qcand._reader import ADM, SES, STORE_NAME, _toy, st

T = Timing()
IFACE = probe_iface("a", "h")
LOGGER = "awgbot.agent.reserve"


def mid(lo: float, hi: float) -> float:
    return (lo + hi) / 2


def qview(w: str, n: int | None = None, **kw: Any) -> QView:
    word: Any = QView(l="a", g=1, w=cast(Any, w), since=NOW, e=4, n=n)
    return cast(QView, replace(word, **kw))


class Voter:
    """Свой голосующий о её линии: чтение `OwnSeenRead` и входы `OwnEpochs`."""

    def __init__(self, rig: "Rig") -> None:
        self._rig = rig
        self.there = True
        self.view = "uns"
        self.epoch = 4
        self.fact = 4
        self.blind_s = 0.0

    def seen(self, name: str) -> OwnSeen | None:
        if not self.there or name != IFACE:
            return None
        return OwnSeen(name=IFACE, l="a", target="h", view=cast(Any, self.view), since=NOW, epoch=self.epoch,
                       last=None, blind_s=self.blind_s)

    def _did(self, name: str, *what: Any) -> bool:
        if not self.there or name != IFACE:
            return False
        self._rig.log.append(what)
        return True

    def epoch_in(self, name: str, e: int) -> bool:
        if not self._did(name, "epoch_in", e):
            return False
        self.fact = max(self.fact, e)
        self.epoch = max(self.epoch, self.fact)
        self._rig.epochs.append(self.epoch)
        return True

    def raise_to(self, name: str, e: int) -> bool:
        if not self._did(name, "raise", e):
            return False
        self.epoch = max(self.epoch, e)
        self._rig.epochs.append(self.epoch)
        return True

    def rollback(self, name: str) -> bool:
        if not self._did(name, "rollback"):
            return False
        self.epoch = self.fact
        self._rig.epochs.append(self.epoch)
        return True

    def restart(self, name: str) -> bool:
        return self._did(name, "restart")

    def pause(self, l: str, seconds: float) -> bool:
        if not self.there or l != "a":
            return False
        self._rig.log.append(("pause", l, seconds))
        return True


class _Guest:
    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def say(self, slot: int, word: Any) -> bool:
        ok = slot in self._rig.live and self._rig.say_ok
        self._rig.log.append(("gw", slot, word, ok, self._rig.voter.epoch))
        return ok

    def alive(self, slot: int) -> bool:
        if self._rig.hook is not None:
            self._rig.hook()
        return slot in self._rig.live

    def peers(self) -> tuple[Any, ...]:
        return ()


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


class _Keys:
    """Ключи её линии у этого сервера (`rig.keys`): одни и те же — входу процесса (`chosen`) и снимку фактов (`info`,
    `code_box`), как у настоящей стороны ключей."""

    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def chosen(self, pkg: PkgIn | None) -> PeerKeys | None:
        return self._rig.keys

    def info(self, pkg: PkgIn | None) -> PeerQ | None:
        k = self._rig.keys
        return None if k is None else PeerQ(q_gen=k.q_gen, qf=k.qf, thr=k.thr, own=bool(k.y), box=bool(k.qbox))

    def code_box(self, pkg: PkgIn | None) -> bool:
        k = self._rig.keys
        return (k is not None and pkg is not None and bool(k.cbox)
                and (int(k.m_gen), str(k.mf)) == (int(pkg.m_gen), str(pkg.mf)))


@dataclass
class Rig:
    base: Path
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    conf: DictConf
    store: Any
    session: Any
    take: Any
    first: CandData
    live: set[int]
    voter: Any = None
    guest: Any = None
    log: list[tuple[Any, ...]] = field(default_factory=list)
    epochs: list[int] = field(default_factory=list)
    sent: list[Event] = field(default_factory=list)
    blocks: dict[str, Any] = field(default_factory=dict)
    inn: InView = field(default_factory=inn)
    ses: SessionView = SES
    adm: PeerAdminView = ADM
    alive: bool = True                                   # вторая сторона на связи (`Session.alive`)
    linked: bool = True                                  # слово второй стороне уходит
    say_ok: bool = True                                  # слово шлюзу с живым каналом уходит
    disk_fail: bool = False
    fail: Callable[[Event], bool] | None = None
    hook: Callable[[], None] | None = None
    machine: Any = None
    eye: Any = None
    engine: Any = None
    reader: Any = None
    side: Any = None
    answered: int = 0
    keys: PeerKeys | None = None                         # ключи её линии у этого сервера
    pkg: PkgIn | None = None                             # отметка её пакета у меня
    inputs: list[tuple[str, str, Any]] = field(default_factory=list)   # входы процесса: номер, чем, сам вход
    on_input: Callable[[], None] | None = None           # зовётся, когда вход положен: до события запуска

    # ── мир вокруг ───────────────────────────────────────────────────────────
    def pair(self, role: str = ACCEPTER) -> None:
        row: dict[str, Any] = dict(name=STORE_NAME, host="198.51.100.7", link=LINK, cidr="192.0.2.0/30",
                                   pair_port=51820, peer_port=51821, role=role, bot="beta_bot",
                                   created=self.clock.moment())
        self.store.reset("peer").answer("peer", Peer(**row))

    def unpair(self) -> None:
        self.store.reset("peer").answer("peer", None)

    def own(self) -> Timing:
        return own_timing(self.conf)

    def quo(self, **kw: Any) -> StQuo:
        """Её слово о кворуме: включён, цифры и порт — как свои, пока тест не сказал иного."""
        own = self.own()
        return replace(StQuo(l="a", g=1, members=FORM.members, active=True, why=(), port=own.port, tm=own.digits()),
                       **kw)

    def said(self, quo: StQuo | None = None, **kw: Any) -> None:
        self.ses = replace(self.ses, peer_st=st(quo, **kw), peer_st_at=NOW)

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    def _block(self, kind: str = "dead") -> Any:
        return self.blocks.get(kind)

    def _pair_out(self, word: Any) -> bool:
        if self.linked:
            self.log.append(("pair", word))
        return self.linked

    def _pair_say(self, effect: object, key: str) -> Event | None:
        word = getattr(effect, "word")
        kind = str(getattr(word, "KIND", ""))
        if self.linked:
            self.log.append(("pair", word))
            return Event("effect:pair_said", kind)
        return Event("effect:pair_lost", kind) if getattr(effect, "once", False) else None

    def take_in(self, oid: str, by: str, secret: Any) -> None:
        self.inputs.append((oid, by, secret))
        self.log.append(("open_input", oid, by, tuple(x for x, _ in secret.points), secret.t))
        if self.on_input is not None:
            self.on_input()

    def take_out(self, oid: str) -> None:
        self.log.append(("open_drop", oid))

    def whole(self, *where: Any) -> None:
        """Обязательства шлюзов пишутся и снимаются только вместе с решением."""
        d = self.data()
        assert d.took is None or d.taking is not None, where

    # ── чтения ───────────────────────────────────────────────────────────────
    def data(self) -> CandData:
        d = self.engine.row(KEY).data
        assert isinstance(d, CandData)
        return d

    def rules(self) -> list[str]:
        """Сработавшие строки таблицы автомата по порядку (номера без имени автомата)."""
        rows = self.kernel.conn().execute("SELECT rule FROM rsv_trace WHERE machine = ? ORDER BY n", (KEY,))
        return [str(r[0]).rsplit(".", 1)[-1] for r in rows if r[0]]

    def waiting(self) -> int:
        """Сколько действий автомата ждёт в очереди."""
        rows = self.kernel.conn().execute("SELECT count(*) FROM rsv_effect WHERE state = 'wait'")
        return int(rows.fetchone()[0])

    def gw(self, kind: str) -> list[tuple[int, Any]]:
        """Слова названного вида, ушедшие шлюзам основы, по порядку: (слот, слово)."""
        return [(x[1], x[2]) for x in self.log if x[0] == "gw" and x[3] and x[2].KIND == kind]

    def paired(self, kind: str) -> list[Any]:
        """Слова названного вида, ушедшие второй стороне."""
        return [x[1] for x in self.log if x[0] == "pair" and x[1].KIND == kind]

    def at(self, *head: Any) -> int:
        """Место первой записи журнала стенда с таким началом; нет её — отказ."""
        return next(i for i, x in enumerate(self.log) if x[:len(head)] == head)

    def has(self, *head: Any) -> bool:
        return any(x[:len(head)] == head for x in self.log)

    # ── шаги ─────────────────────────────────────────────────────────────────
    def send(self, kind: str, body: object = None) -> str:
        """Событие автомату мимо стороны (сосед либо другой вход)."""
        return str(self.engine.send(KEY, Event(kind, body))).rsplit(".", 1)[-1]

    def pump(self) -> None:
        """Такт движка: поставленные действия автомата исполняются."""
        self.engine.tick()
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
                self.side.guest_word(slot, qview(w, n=word.n, e=word.e))
            asks = self.gw("qask")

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

    def decide(self) -> "Rig":
        """Окна «нет» вышли: решение записано, шлюзам ушло «забираю»."""
        assert self.run(T.hold_s + 5, until=lambda: bool(self.gw("qtake"))), self.rules()
        return self

    def restart(self) -> "Rig":
        """Процесс перезапущен: новые движок, машина и сторона над той же базой; голосующий — на своём факте."""
        self.voter.epoch = self.voter.fact
        _assemble(self)
        return self


def _assemble(rig: Rig) -> None:
    rig.machine = CandMachine(mid)
    rig.eye = OwnEye(rig.voter.seen, rig.clock.monotonic)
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
    keys = _Keys(rig)
    rig.reader = CandReader(engine, rig.session, rig.store, rig.take, rig.conf, name=lambda: "Alpha", eye=rig.eye,
                            mem=rig.machine.hold, pkeys=keys, pkg=lambda: rig.pkg, admin_open=lambda: False)
    spec = cand_table.spec(rig.reader, rig.clock.clock)

    def first() -> Row:
        return replace(spec.initial(), data=rig.first)

    def in_view(row: Row) -> InView:
        return rig.inn

    def session_view(row: Row) -> SessionView:
        return rig.ses

    def admin_view(row: Row) -> PeerAdminView:
        return rig.adm

    engine.register(replace(spec, initial=first), view=cand_table.view)
    engine.register(_toy("in", ("quorum:open",)), view=in_view)
    engine.register(_toy("session"), view=session_view)
    engine.register(_toy("peer_admin"), view=admin_view)
    # слово шлюзу основы — тем же кодом, что в продукте: одна попытка без канала закрывает действие
    carrier = SimpleNamespace(_guest=rig.guest, _c=SimpleNamespace(slots=None))
    gw_say: Any = PairSession.gw_say
    engine.executor(GwSay, lambda effect, key: gw_say(carrier, effect, key))
    engine.executor(PairSay, rig._pair_say)
    engine.start()
    engine.send = sending                                # события самого старта движка тесту не нужны
    rig.engine = engine
    rig.side = CandSide(engine, cast(Kernel, _Disk(rig)), rig.session, rig.guest, rig.clock.clock,
                        rig.clock.monotonic, rig.reader, rig.machine, rig.eye, rig.voter,
                        CandExec(engine, rig.kernel, rig.take, keys, lambda: rig.pkg, rig.eye))


def make(tmp_path: Path, *, data: CandData | None = None, paired: bool = True, live: tuple[int, ...] = (1, 2),
         settings: dict[str, object] | None = None) -> Rig:
    """Принявший сервер пары (линия `b`): линия второй стороны — `a`, её состав — в строке, её кворум включён её
    словом, гостевые каналы её шлюзов живы, свой голосующий её не видит."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    kernel = kernel_db(tmp_path / "qside.db")
    with kernel.tx(immediate=True) as cur:
        for table in fsm_store.TABLES:
            for statement in table.statements:
                cur.execute(statement)
    rig = Rig(base=tmp_path, kernel=kernel, clock=FakeClock(), events=EventLog("reserve", kernel=kernel),
              conf=DictConf((*qm.SETTINGS, ASK_S), settings), store=fake(PairStore), session=fake(Session),
              take=fake(Take), first=data if data is not None else CandData(peer=FORM), live=set(live))
    rig.voter = Voter(rig)
    rig.guest = _Guest(rig)
    rig.session.answer_with("alive", lambda: rig.alive)
    rig.session.answer_with("say", rig._pair_out)
    rig.take.answer_with("block", rig._block)
    rig.take.answer_with("open_input", rig.take_in)
    rig.take.answer_with("open_drop", rig.take_out)
    rig.store.answer("peer_name", STORE_NAME)
    if paired:
        rig.pair()
    else:
        rig.unpair()
    rig.said(rig.quo())
    _assemble(rig)
    return rig


__all__ = ["IFACE", "LOGGER", "Rig", "T", "Voter", "make", "mid", "qview"]
