"""_make.py — стенд общей сборки кворума сервера: `build` над настоящим движком автоматов и временной базой.

Стороны кандидата собраны той же сборкой. Их соседи — подставные из стендов сторон: процесс открытия (`take`: входы —
`inputs`, уборка — `drops`, причины «не начнётся» — `blocks`), гостевой канал шлюзов основы (живые слоты — `live`,
слова — в общем журнале `log`), сторона гостя (`guest`), её пакет и отметка «открывал бот» (`pkg`, `admin_open`).
Игрушечные соседи движка: `peer_admin`, приёмник `quorum:open` у `in` (`opens`) и `quorum:back` у `back` (`backs`;
отказ — `in_fail`, `back_fail`). Каналы конфигурации своих шлюзов живы по `own_live`. Ядро сборке отдано через
обёртку: `to_disk` кладёт в журнал стенда запись со стадией решения кандидата на этот миг — порядок «диск раньше
слова» виден тесту. Её слово о кворуме — `she_says(her_quo())`, её состав — `her_form()`.

Основа — стенд ключей пары (`pair_keys`): ядро, стоящие часы, настоящий `State` таблицы `st_reserve` и настоящие ключи
пары первого поколения; таблицы движка — в той же базе. Движок с игрушечными соседними автоматами и писателем роли
журнала — стенда стороны лидера (`qlead`: `engine_of`, его `Rig` — поле `rig`). Соседи — подставные по договорам:
сессия (сказанное — `said`), слоты (шлюзы 1 и 2), `peers` и сторона хоста (мир за ними — стенда зондов, поле `world`),
адреса серверов. События — по каталогу в строгом режиме. Слова автомата второму серверу идут действием движка
(`PairSay`): его исполнитель в продукте называет сессия, здесь — стенд (слово ложится в тот же `said`). Исполнителя
действий над ключом кворума называет сама сборка — стенд его не подменяет. Шов датаграмм — новый на каждый `net()` (`seams`); сокет ответчика читает общую очередь `inbox`, пишет
в `out`, а пустое ожидание на нём сдвигает часы стенда на свой срок — оборот долгой задачи идёт без настоящего сна.

Шаги: `round` — такт кворума и такт движка; `enable` — до события включения голосования; `confirm` — подтверждения
всех держателей; `probe` — проба узла датаграммой через ответчик; `leading` — всё это и пробы всех голосующих.
«Перезапуск» — `restart`: новый движок и новая сборка над той же базой и теми же соседями.

`watched(caplog)` — тело общей проверки модулей тестов: ни одна строка журнала не несёт точек, ящиков и ключей зондов.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator, cast

from awgbot.agent.peers import api as peers_api
from awgbot.agent.quorum import model as qm
from awgbot.agent.reserve import model as reserve_model
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.table import Event, GwSay, PairSay
from awgbot.agent.reserve.fsm.views import CandView, PeerAdminView
from awgbot.agent.reserve.quorum import cand_krec, qk_record
from awgbot.agent.reserve.quorum.api import Dgram, QuorumHost
from awgbot.agent.reserve.quorum.build import build
from awgbot.agent.reserve.quorum.lead_facts import own_timing
from awgbot.agent.reserve.quorum.lead_side import LeadSide
from awgbot.agent.reserve.quorum.probe_model import Addrs, probe_iface
from awgbot.agent.reserve.quorum.serve_model import LeadReads
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.reserve.session.session import PairSession
from awgbot.agent.reserve.take.api import Take
from awgbot.agent.slots import api as slots_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Live
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.gwchan import snapshot as snapshot_wire
from awgbot.agent.wire.pair import st as st_wire
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum import members as members_wire
from awgbot.agent.wire.quorum import probe as probe_wire
from awgbot.agent.wire.quorum import words
from tests5.kit import DictConf, EventLog, fake
from tests5.reserve.pair_keys import _make as keys_make
from tests5.reserve.qbuild import _units
from tests5.reserve.qbuild._cand import Disk, OwnEpoch, hearing
from tests5.reserve.qbuild._units import LOGGER, codes, lines
from tests5.reserve.qcand._host import Guest
from tests5.reserve.qcand._make import NOW
from tests5.reserve.qcand._reader import st as peer_word
from tests5.reserve.qcand._side import _Guest
from tests5.reserve.qlead import _make as lead_make
from tests5.reserve.qprobe import _make as probe_make
from tests5.reserve.qsock._make import Stop

ENABLED = "evt_reserveQuorum_enabled"
QKEYS_KEY = qk_record.KEY
PKEYS_KEY = cand_krec.KEY
PROBES_KEY = probe_make.KEY
SRC_PORT = 40123                         # порт источника проб стенда
INDEX = 7                                # индекс основного интерфейса в ядре системы
BENCHES: list["Bench"] = []
# сети зоны читает план адресов зондов (пересечения с блоком зондов) — у продукта они объявлены резервом
ZONE_NETS = (reserve_model.ZONE_CIDR, reserve_model.ZONE_RF_CIDR, reserve_model.ZONE_TG_CIDR, reserve_model.ZONE_POOL)

_qw: Any = words
_pw: Any = probe_wire
_sn: Any = snapshot_wire
_st: Any = st_wire
_mf: Any = members_wire

Datagram = tuple[bytes, tuple[str, int]]


def _low(lo: float, hi: float) -> float:
    return lo


def snapshot(quo: Any = None) -> Any:
    """Снимок шлюза, в котором назван только блок `quo`."""
    body: dict[str, Any] = {f.name: None for f in fields(_sn.Snapshot)}
    body["quo"] = quo
    return _sn.Snapshot(**body)


def lead_fits(x: LeadSide) -> LeadReads:
    """Проверка типов: сторона лидера исполняет чтения общей части."""
    return x


@dataclass
class Seam:
    """Мир за подставным швом одного сокета."""
    bench: "Bench"
    dgram: Any
    fd: int | None = None

    @property
    def purpose(self) -> str:
        return self.bench.fds.get(self.fd, "") if self.fd is not None else ""

    def _adopt(self, fd: int) -> None:
        self.fd = fd

    def _send(self, data: bytes, to: tuple[str, int]) -> bool:
        if self.purpose == "quo_responder":
            self.bench.out.append((data, to))
        return self.fd is not None

    def _recv(self, timeout: float) -> Datagram | None:
        if self.purpose != "quo_responder":
            return None
        if self.bench.inbox:
            return self.bench.inbox.pop(0)
        if timeout > 0:
            self.bench.rig.shift(timeout)                # ожидание прошло впустую: время стенда ушло на его срок
        return None

    def _close(self) -> None:
        self.fd = None


@dataclass
class Bench:
    base: Any                            # стенд ключей пары: ядро, часы, `State`, ключи, строка пары
    rig: Any                             # стенд стороны лидера: движок, события, настройки, соседи
    world: Any                           # мир за подставными `peers` и стороной хоста
    peers: Any
    host: Any
    record: Any
    take: Any = None
    built: Any = None
    said: list[Any] = field(default_factory=list)
    seams: list[Seam] = field(default_factory=list)
    fds: dict[int, str] = field(default_factory=dict)
    inbox: list[Datagram] = field(default_factory=list)
    out: list[Datagram] = field(default_factory=list)
    stop: Stop = field(default_factory=Stop)
    seq: int = 0
    # ── соседи сторон кандидата ──────────────────────────────────────────────
    kernel: Any = None
    guestlink: Any = None
    guest: Any = None
    voter: Any = None
    pkg: Any = None
    admin_open: bool = False
    live: set[int] = field(default_factory=set)          # слоты шлюзов основы с живым гостевым каналом
    own_live: set[int] = field(default_factory=lambda: {1, 2})   # свои слоты с живым каналом конфигурации
    say_ok: bool = True
    hook: Any = None
    log: list[tuple[Any, ...]] = field(default_factory=list)
    blocks: dict[str, Any] = field(default_factory=dict)
    inputs: list[tuple[str, str, Any]] = field(default_factory=list)
    drops: list[str] = field(default_factory=list)
    opens: list[Any] = field(default_factory=list)
    backs: list[Any] = field(default_factory=list)
    in_fail: bool = False
    back_fail: bool = False
    answered: int = 0

    # ── мир за подставными соседями ──────────────────────────────────────────
    def _say(self, word: Any) -> bool:
        self.said.append(word)
        return True

    def _block(self, kind: str = "dead") -> Any:
        return self.blocks.get(kind)

    def _open_input(self, oid: str, by: str, secret: Any) -> None:
        self.inputs.append((oid, by, secret))
        self.log.append(("open_input", oid, by))

    def _open_drop(self, oid: str) -> None:
        self.drops.append(oid)

    def _own_alive(self, slot: int) -> bool:
        return int(slot) in self.own_live

    def _gw_say(self, effect: object, key: str) -> Any:
        # слово шлюзу действием автомата — тем же кодом, что в продукте: гостевой канал либо служба слотов
        carrier = SimpleNamespace(_guest=self.guestlink, _c=SimpleNamespace(slots=self.rig.slots))
        say: Any = PairSession.gw_say
        return say(carrier, effect, key)

    # ── линия второй стороны ─────────────────────────────────────────────────
    @property
    def her(self) -> str:
        return "b" if self.rig.line == "a" else "a"

    @property
    def her_iface(self) -> str:
        return str(probe_iface(cast(Any, self.her), "h"))

    def her_form(self, g: int = 1) -> Any:
        her = self.her
        return _mf.MembersForm(her, g, (her, self.rig.line, f"{her}1", f"{her}2"))

    def her_quo(self, **kw: Any) -> Any:
        """Её слово о кворуме: включён, состав — её, цифры и порт — как свои."""
        own = own_timing(self.rig.conf)
        quo: Any = _st.StQuo(l=self.her, g=1, members=self.her_form().members, active=True, why=(), port=own.port,
                             tm=own.digits())
        return replace(quo, **kw)

    def she_says(self, quo: Any = None, **kw: Any) -> None:
        self.rig.put("session", peer_st=peer_word(quo, **kw), peer_st_at=NOW)

    def stage(self) -> str | None:
        """Стадия решения кандидата её линии; решения нет либо не узнать — `None`."""
        try:
            taking = self.rig.engine.view(CandView).taking
        except Exception:                                # noqa: BLE001 — запись журнала стенда сборку не роняет
            return None
        return None if taking is None else str(taking.stage)

    def gw(self, kind: str) -> list[tuple[int, Any]]:
        """Слова названного вида, ушедшие шлюзам основы по гостевому каналу: (слот, слово)."""
        return [(x[1], x[2]) for x in self.log if x[0] == "gw" and x[3] and x[2].KIND == kind]

    def at(self, *head: Any) -> int:
        """Место первой записи журнала стенда с таким началом; нет её — отказ."""
        return next(i for i, x in enumerate(self.log) if x[:len(head)] == head)

    def answer(self, says: dict[int, str] | None = None) -> None:
        """Шлюзы основы отвечают на круги опроса, на которые ещё не отвечали (не назван — «не вижу»)."""
        asks = self.gw("qask")
        while self.answered < len(asks):
            slot, word = asks[self.answered]
            self.answered += 1
            w = (says or {}).get(slot, "uns")
            if w:
                self.q.guest_word_in(slot, _qw.QView(l=word.l, g=word.g, w=w, since=NOW, e=word.e, n=word.n))
            asks = self.gw("qask")

    def drive(self, seconds: float, *, says: dict[int, str] | None = None, until: Callable[[], bool] | None = None,
              tick: bool = False) -> bool:
        """Секунда за секундой: оборот долгой задачи (либо такт кворума), затем ответы шлюзов основы."""
        for _ in range(int(seconds)):
            self.rig.shift(1)
            if tick:
                self.q.tick()
            else:
                self.turn()
            self.answer(says)
            if until is not None and until():
                return True
        return False

    def _socket(self, purpose: str, addr: str, port: int | None = None, iface: str | None = None) -> int:
        fd = 100 + len(self.fds)
        self.fds[fd] = purpose
        return fd

    def _net(self) -> Any:
        seam = Seam(self, fake(Dgram))
        for op in ("adopt", "send", "recv", "close"):
            seam.dgram.answer_with(op, getattr(seam, f"_{op}"))
        self.seams.append(seam)
        return seam.dgram

    # ── сборка ───────────────────────────────────────────────────────────────
    def assemble(self, routes: Any = None, **named: Any) -> Any:
        """Сборка кворума на нынешний движок стенда (движок не трогается); `named` — аргументы теста поверх своих."""
        rig = self.rig
        mine: dict[str, Any] = dict(record=self.record, name=lambda: str(rig.me), pkg=lambda: self.pkg,
                                    admin_open=lambda: self.admin_open, routes=routes, ifindex=lambda name: INDEX)
        mine.update(named)
        return build(rig.engine, self.kernel, self.base.state, rig.keys, self.take, rig.session, self.guestlink,
                     self.guest, rig.store, self.host, rig.slots, self.peers, rig.traffic, rig.updates, rig.conf,
                     self._net, rig.clock.clock, rig.clock.monotonic, _low, **mine)

    def _pair_say(self, effect: object, key: str) -> Event:
        word = getattr(effect, "word")
        self.said.append(word)
        return Event("effect:pair_said", str(getattr(word, "KIND", "")))

    def restart(self, *, start: bool = True, routes: Any = None, **named: Any) -> "Bench":
        lead_make.engine_of(self.rig, specs={
            "in": hearing("in", "quorum:open", self.opens, lambda: self.in_fail),
            "back": hearing("back", "quorum:back", self.backs, lambda: self.back_fail),
        }, more=(("peer_admin", "idle", PeerAdminView),))
        # слова автоматов второму серверу и шлюзам идут действиями движка: исполнители в продукте — сессии
        self.rig.engine.executor(PairSay, self._pair_say)
        self.rig.engine.executor(GwSay, self._gw_say)
        self.built = self.assemble(routes, **named)
        self.rig.side = self.built.lead
        if start:
            self.rig.engine.start()
        return self

    @property
    def q(self) -> Any:
        return self.built.quorum

    # ── чтения стенда ────────────────────────────────────────────────────────
    def words(self, kind: type) -> list[Any]:
        """Слова второму серверу этого типа по порядку."""
        return [w for w in self.said if isinstance(w, kind)]

    def gw_said(self) -> list[tuple[int, str, dict[str, Any]]]:
        return [(c["slot"], c["kind"], dict(c["body"])) for c in self.rig.slots.calls_of("say")]

    def touched(self) -> list[int]:
        return [c["slot"] for c in self.rig.slots.calls_of("channel_touch")]

    def raw(self, key: str) -> str | None:
        return cast("str | None", self.base.state.get(key))

    def mono(self) -> float:
        return float(self.rig.clock.monotonic())

    def secrets(self) -> set[str]:
        out = set(self.base.secrets())
        rec = qk_record.load(self.raw(QKEYS_KEY))
        if rec is not None:
            out.add(rec.box)
            out.update(y for _, y in rec.points)
        for w in self.words(_qw.QKeys):
            out.update(v for v in (w.cy, w.cbox, w.y, w.qbox) if v)
        for w in self.words(_qw.QProbe):
            out.update(v for v in (w.probe.priv, w.probe.psk) if v)
        return {s for s in out if s}

    # ── шаги ─────────────────────────────────────────────────────────────────
    def round(self) -> None:
        self.q.tick()
        self.rig.engine.tick()

    def enable(self) -> "Bench":
        """Такты до события включения голосования; предложенный состав вторая сторона подтверждает один раз."""
        acked = False
        for _ in range(10):
            if self.rig.told(ENABLED):
                break
            self.round()
            mem = self.words(_qw.QMem)
            if mem and not acked:
                self.q.word_in(_qw.QMemOk(mem[-1].l, mem[-1].g))
                acked = True
        why = [off.code for off in self.q.off()]
        assert len(self.rig.told(ENABLED)) == 1, f"голосование не включилось за десять кругов: {why}"
        return self

    def snapshot(self, quo: Any = None) -> Any:
        return snapshot(quo)

    def quo(self, w: str = "see") -> Any:
        """Блок `quo` снимка шлюза с нынешним многочленом."""
        info, st = self.q.keys(), self.q.st_part()
        return _sn.QuoSnap(w=w, since="", g=st.g, e=self.rig.jrn.epoch, q=info.q_gen, qf=info.qf)

    def ok_word(self) -> Any:
        """Слово `qkeys_ok` на последнее сказанное `qkeys`."""
        w = self.words(_qw.QKeys)[-1]
        return _qw.QKeysOk(l=w.l, m_gen=w.m_gen, c_gen=w.c_gen, mf=w.mf, q_gen=w.q_gen, qf=w.qf)

    def confirm(self) -> "Bench":
        """Все держатели подтвердили многочлен: второй сервер — словом, шлюзы — снимками."""
        self.q.word_in(self.ok_word())
        for slot in self.rig.ids:
            self.q.snapshot_in(slot, self.snapshot(self.quo()))
        self.round()
        return self

    def turn(self) -> None:
        self.built.socks.task.turn(self.stop)

    def probe(self, node: str, w: str = "see") -> Any:
        """Проба узла датаграммой с адреса его зонда; ответ ответчика этому адресу разобран, нет — `None`."""
        self.seq += 1
        st = self.q.st_part()
        p = _pw.Probe(self.rig.line, st.g, node, self.rig.jrn.epoch, w, self.seq)
        src = (str(qaddrs.node_addr(self.rig.line, node)), SRC_PORT)
        self.inbox.append((p.encode(), src))
        before = len(self.out)
        for _ in range(3):                               # первый оборот может уйти на открытие сокета
            if not self.inbox:
                break
            self.turn()
        got = [data for data, to in self.out[before:] if to == src]
        return _pw.Reply.parse(got[-1]) if got else None

    def leading(self) -> "Bench":
        """Голосование включено, держатели подтверждены, все голосующие видят: право записи есть."""
        self.enable().confirm()
        for node in self.rig.voters():
            self.probe(node)
        self.q.tick()
        assert self.rig.state() == "leading", self.rig.state()
        return self


def watched(caplog: Any) -> Iterator[None]:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    BENCHES.clear()
    yield
    text = caplog.text
    assert not [b for b in BENCHES for s in b.secrets() if s in text], "секрет в строке журнала"


def make(tmp_path: Path, *, role: str = "inviter", gateways: tuple[int, ...] = (1, 2), start: bool = True) -> Bench:
    """Сервер пары (пригласивший — линия `a`) со шлюзами слотов 1 и 2; голосование ещё не включено."""
    base = keys_make.make(tmp_path, name="qbuild.db")
    base.init()
    with base.kernel.tx(immediate=True) as cur:
        for table in fsm_store.TABLES:
            for statement in table.statements:
                cur.execute(statement)
    session, slots = fake(Session), fake(slots_api.Api)
    peers, host, record = fake(peers_api.Api), fake(QuorumHost), fake(Addrs)
    rig = lead_make.Rig(base=tmp_path, kernel=base.kernel, clock=base.clock,
                        events=EventLog("reserve", kernel=base.kernel),
                        conf=DictConf((*qm.SETTINGS, *ZONE_NETS, reserve_model.ASK_S), {}),
                        keys=base.keys, session=session, store=base.store, slots=slots,
                        traffic=fake(traffic_api.Api), updates=fake(updates_api.Api))
    world = probe_make.Rig(kernel=base.kernel, clock=base.clock, state=cast(Any, None), store=base.store,
                           session=session, peers=peers, host=host, lead=None, addrs=record, view=None)
    units = _units.Rig(clock=base.clock, lead=None, probes=None, point_of=None, session=session, slots=slots,
                       addrs=record, store=base.store)
    bench = Bench(base=base, rig=rig, world=world, peers=peers, host=host, record=record, take=fake(Take))
    bench.kernel, bench.voter = Disk(bench), OwnEpoch(bench)
    bench.guestlink, bench.guest = _Guest(cast(Any, bench)), Guest(cast(Any, rig))
    bench.take.answer_with("block", bench._block)
    bench.take.answer_with("open_input", bench._open_input)
    bench.take.answer_with("open_drop", bench._open_drop)
    slots.answer_with("channel_alive", bench._own_alive)
    rig.views["peer_admin"] = PeerAdminView(named=False, same=False, clash=False)
    for op in ("ifaces", "params", "addrs", "show", "drop", "addr_put", "addr_drop", "probe_put"):
        peers.answer_with(op, getattr(world, f"_{op}"))
    for op in ("quo_state", "quo_up", "quo_down", "quo_wipe"):
        host.answer_with(op, getattr(world, f"_{op}"))
    host.answer_with("socket", bench._socket)
    session.answer_with("say", bench._say)
    session.answer("alive", True)
    session.answer("st_changed", None)
    session.answer("peer_st", probe_make.peer_st(quorum=probe_make.quo("b" if role == "inviter" else "a")))
    session.answer("you", None)
    slots.answer("channel_touch", None)
    slots.answer("lan_space", None)
    slots.answer("say", True)
    slots.answer_with("channel", units._channel)
    slots.answer_with("link", units._link)
    record.answer("own_ip", probe_make.OWN)
    record.answer("peer_ip", probe_make.PEER_IP)
    rig.traffic.answer("live", Live(online=2, flowing=True))
    rig.updates.answer("running", False)
    rig.pair(role)
    rig.gateways(*gateways)
    bench.restart(start=start)
    BENCHES.append(bench)
    return bench


__all__ = ["BENCHES", "Bench", "ENABLED", "INDEX", "LOGGER", "NOW", "PKEYS_KEY", "PROBES_KEY", "QKEYS_KEY", "SRC_PORT", "Seam", "codes",
           "lead_fits", "lines", "make", "snapshot", "watched"]
