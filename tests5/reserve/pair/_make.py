"""Подъём подпакета пары (`reserve/pair`: автоматы `pair`, `peer_admin`; `Pairing`, `PeerAdmin`) для тестов.

Договор (`pair/api.py`, раздел «Сборка»): `build(engine, kernel, store, compat, keys, host, identity, telegram,
settings, configs, slots, zone, rfpeer, clock)`; `PeerAdmin` — тем же `build.py` над `engine`, `identity`. Что стенд
решает сам (догадки о сборке — только здесь; на стыке правится этот файл):

1. `build` зовётся по его докстроке: позиционные аргументы договора и именованные сверх него — `firewall`
   (подставной) и `say` (слово мимо очереди действий: тело `pair_ok`) — запись стенда в `Rig.said`, как и слова
   `PairSay`; `base_line` — линия своей базы, если стенд её задал (`make(base_line=…)`), иначе `None`; `leftovers` — два
   подставных подпакета (`needs.Unpaired`, `Rig.leftovers`): первый в транзакции удаления пары снимает ключи
   `st_reserve` из `LEFT_KEYS` (как подпакет со своим состоянием о паре), второй пуст (тест задаёт ему отказ);
   `Rig.session_up = False` — сессии со второй стороной нет: слово мимо очереди не уходит, ответ `False`. Ответ — пара
   `(Pairing, PeerAdmin)`; `link_live` — подставное чтение линка со слов ядра (`needs.LinkLive`, `Rig.link_live`): по
   умолчанию «пира нет», адрес подключившегося задаёт `Rig.seen_from`. Автоматы `pair`, `peer_admin` и исполнителей
   `LinkAct`
   регистрирует сборка; шаг старта (`Engine.start()`) стенд делает после сборки, как шаг `reserve.start`.
2. Движок — настоящий (`fsm/machines.Machines`) над временной базой с таблицами каркаса и таблицами `pair/store`.
   Соседние автоматы, чьи проекции может читать снимок фактов `pair`, — игрушечные, проекция — поле стенда
   (`Rig.views`). Исполнитель `PairSay` (у продукта — сеанс) — запись стенда: слово в `Rig.said`, исход
   `effect:pair_said` с видом слова (как обещает договор сеанса). Исполнители действий зоны (у продукта — сборка
   зоны) — `zone.execute` подставной зоны.
3. Нижние подпакеты `pair/store` и `pair/keys` — настоящие над той же базой; `compat`, `identity`, `telegram`,
   `configs`, `slots`, `zone`, `rfpeer`, `firewall`, сторона хоста `PairHost` — `fake(Протокол)` с ответами по
   умолчанию ниже.
4. Номер сработавшей строки таблицы — столбец `rule` журнала переходов движка (`rsv_trace`): `Engine.trace` его не
   отдаёт. Сверка номера — по хвосту после последней точки («pair.T17» и «T17» — одно), буква-подстрока допустима
   («T05b» — строка T05).
5. Код сопряжения у второй стороны стенда — `wire/sas` доменом пары: `code(id, None, eph принявшего, eph
   пригласившего, K)`, ключ сопряжения — `pair_key(id, K)` (как в 4.2.0). Ключ подписи сессии сопряжения у обеих
   сторон один (сверяется равенством сторон, не формулой).
6. Если после верного кода тело `pair_ok` не сказано, стенд просит его событием `word:pair_ok_body` (так названа
   «просьба сессии» в перечне событий) — `Rig.ask_pair_ok`.
"""
from __future__ import annotations

import base64
import ipaddress
import re
import secrets
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.channels.telegram import api as tg_api
from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.configs import api as configs_api
from awgbot.agent.firewall import api as fw_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Binding, Participant
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.peers.model import LinkLive as LinkSeen
from awgbot.agent.reserve.fsm import store as fsm_store
from awgbot.agent.reserve.fsm.machines import Machines
from awgbot.agent.reserve.fsm.table import Event, MachineSpec, PairSay
from awgbot.agent.reserve.fsm.views import (BackView, CandView, GuestHostView, InView, JrnView, LeadView, OutView,
                                            PairView, PeerAdminView, RecordView, RightView, SessionView)
from awgbot.agent.reserve.model import SETTINGS as RESERVE_SETTINGS
from awgbot.agent.reserve.pair.api import PairHost
from awgbot.agent.reserve.pair.compat.api import Compat
from awgbot.agent.reserve.pair.compat.model import Side
from awgbot.agent.reserve.res.model import Direction
from awgbot.agent.reserve.rfpeer.api import RfPeer
from awgbot.agent.reserve.zone import model as zone_model
from awgbot.agent.reserve.zone.api import Zone
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.wire import keys as wire_keys
from awgbot.agent.wire import token as wtoken
from awgbot.agent.wire.pair import words
from awgbot.agent.wire.pair.words import AwgParam
from awgbot.core.link.model import Obf, PairKeys, PairSecret, PairStaged, PairState
from awgbot.core.model import Ran
from awgbot.proto.release import LINE, VERSION
from tests5.kit import DictConf, EventLog, FakeClock, fake, kernel_db
from tests5.reserve.fsm._make import Data, initial

# ── данные-заглушки: ключи собраны в коде, адреса — документационные сети, имена — example.org ──
DECLARED = tuple(d for d in RESERVE_SETTINGS if not d.secret)
PAIR_CIDR = "198.51.100.12/30"                          # /30 линка пары у пригласившего
ACCEPTOR4, INVITER4 = words.pair_hosts(PAIR_CIDR)       # принявший — первый хост /30, пригласивший — второй
PAIR_PORT, CHANNEL_PORT = 47101, 8788
SETTINGS: dict[str, object] = {"reserve.ready": True, "reserve.pair_cidr": PAIR_CIDR, "reserve.pair_port": PAIR_PORT,
                               "reserve.pair_channel_port": CHANNEL_PORT, "reserve.rf_via_mine": True}
OWN_HOST = "alpha.example.org"
PEER_HOST = "beta.example.org"
PEER_LINK_PORT = 47102


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def _priv(n: int) -> str:
    return _b64(bytes([n]) * 32)


INV_SELF_PRIV = _priv(0x31)                              # закрытый ключ линка приглашения у пригласившего
INV_SELF_PUB = wire_keys.pubkey_of(INV_SELF_PRIV)
INV_PEER_PRIV = _priv(0x32)                              # закрытый ключ принимающей стороны (едет строкой)
INV_PEER_PUB = wire_keys.pubkey_of(INV_PEER_PRIV)
NEW_SELF_PRIV = _priv(0x41)                              # новые ключи линка после кода (`pair_rekey_stage`)
NEW_SELF_PUB = wire_keys.pubkey_of(NEW_SELF_PRIV)
NEW_PEER_PRIV = _priv(0x42)
NEW_PEER_PUB = wire_keys.pubkey_of(NEW_PEER_PRIV)
NEW_PSK = _priv(0x43)
OBF = Obf(jc="4", jmin="40", jmax="70", s1="10", s2="20", s3="30", s4="40", h1="100-200", h2="300-400",
          h3="500-600", h4="700-800")
TOKEN_OBF = wtoken.Obf(jc=4, jmin=40, jmax=70, s=(10, 20, 30, 40), h=((100, 200), (300, 400), (500, 600), (700, 800)))
BOX_OBF = tuple(AwgParam(key=k, value=v) for k, v in (("jc", "4"), ("jmin", "40"), ("jmax", "70"), ("s1", "10"),
                                                        ("s2", "20"), ("s3", "30"), ("s4", "40"), ("h1", "100-200"),
                                                        ("h2", "300-400"), ("h3", "500-600"), ("h4", "700-800")))
ADMIN_SUBJECT = "100000001"                              # администратор этого сервера
PEER_SUBJECT, PEER_SUBJECT2 = "200000002", "300000003"   # администраторы второго сервера
MY_DESC = ({"p": "telegram", "s": ADMIN_SUBJECT, "h": "admin_one"},)
PEER_DESC = ({"p": "telegram", "s": PEER_SUBJECT, "h": "beta_admin"},)
OTHER_LINE = "zz-other-base"                             # линия базы второй стороны (не моя)
SID = "sid-1"
SID2 = "sid-2"


def rid(rule: str) -> str:
    """Номер строки целевой таблицы без имени автомата («pair.T17» → «T17»)."""
    return rule.rsplit(".", 1)[-1]


def is_row(rule: str, row: str) -> bool:
    """Сработала строка `row` (допустима буква-подстрока: «T05b» — строка T05)."""
    return re.fullmatch(re.escape(row) + r"[a-z]?", rid(rule)) is not None


def refusal_code(error: BaseException) -> str:
    """Код отказа действия сопряжения (`PairRefused.why`); у отказа без кода — имя класса."""
    return str(getattr(error, "why", type(error).__name__))


# ── проекции соседних автоматов по умолчанию ──────────────────────────────────
def _views() -> dict[str, Any]:
    return {
        "session": SessionView(up=False, since=None, down_since=None, peer_st=None, peer_st_at=None, peer_version="",
                               line_peer=""),
        "jrn_meta": JrnView(role="holder", epoch=1, holder="self", fence=(), applied=0, acked=0, capture=True),
        "out": OutView(state="home", step="", episode="", epoch=0, since=None, due=None, kind=None, why=None,
                       tg_checked=False),
        "back": BackView(state="idle", episode="", relay_until=None, forced=False, why=None, can_return=False,
                         hold_until=None),
        "in": InView(state="idle", episode="", epoch=0, since=None, kind=None, by=None, due=None, relay_until=None,
                     tg=None, keep=None, why=None),
        "right": RightView(state="mine", since=None, why=None, tries=0, pult_at=None, giving=False),
        "record": RecordView(state="idle", step="", to="", since=None, due=None, fault="", watch_told=False),
        "quorum_lead": LeadView(state="off", fenced=None, adopted=0, armed=False, tie_since=None),
        "quorum_cand": CandView(state="off", taking=None, tie_since=None, code_open=False, code_since=None,
                                code_by=None, tries_left=0),
        "guest": GuestHostView(ro=None, rearm_ask=False, rearm_tg=False),
    }


HOST_WRITES = ("stage", "join", "peer_put", "endpoint_put", "rekey_stage", "rekey", "rollback")
LEFT_KEYS = ("rsv_qkeys", "rsv_pkg_in")                  # ключи `st_reserve`, которые снимает подставной подпакет
AWAY_OUT = "away"                                        # мои пользователи у второго сервера
HOSTING_IN = "serving"                                   # его пользователи у меня


@dataclass
class Rig:
    tmp_path: Path
    name: str
    kernel: Kernel
    clock: FakeClock
    events: EventLog
    conf: DictConf
    state: State
    store: Any
    keys: Any
    host: Any
    identity: Any
    telegram: Any
    configs: Any
    slots: Any
    zone: Any
    rfpeer: Any
    firewall: Any
    compat: Any
    engine: Machines
    pairing: Any = None
    peer_admin: Any = None
    base_line: Any = None                                # линия своей базы (`needs.BaseLine`); `None` — сверки нет
    views: dict[str, Any] = field(default_factory=_views)
    said: list[Any] = field(default_factory=list)
    leftovers: list[Any] = field(default_factory=list)   # подпакеты с остатками пары (`needs.Unpaired`)
    link_live: Any = None                                # линк приглашения со слов ядра (`needs.LinkLive`)
    session_up: bool = True                              # есть ли сессия для слова мимо очереди действий
    mine: Side = field(default_factory=lambda: Side(me=True, name="Alpha", version=VERSION, line=LINE, ready=True,
                                                    gw=True, gen=2, ports=(51820,)))
    direction: Callable[[Side, Side], Direction] = lambda src, dst: Direction(ok=True)

    # ── чтения стенда ────────────────────────────────────────────────────────
    def drain(self, rounds: int = 6) -> None:
        """Очередь действий движка — к исполнению (как такт `reserve.engine`)."""
        for _ in range(rounds):
            self.engine.tick()

    def host_writes(self) -> list[str]:
        """Шаги линка, которые меняют хост (чтения состояния и ключей — не в счёт), по порядку."""
        return [op for op in self.host.ops() if op in HOST_WRITES]

    def said_of(self, kind: type) -> list[Any]:
        return [w for w in self.said if isinstance(w, kind)]

    def rules(self, machine: str = "pair") -> list[tuple[str, str, str, str]]:
        """Сработавшие строки автомата по порядку: (откуда, событие, куда, номер строки)."""
        rows = self.kernel.conn().execute("SELECT src, event, dst, rule FROM rsv_trace WHERE machine = ? ORDER BY n",
                                          (machine,)).fetchall()
        return [(str(a), str(b), str(c), str(d)) for a, b, c, d in rows]

    def fired(self, row: str, machine: str = "pair") -> bool:
        return any(is_row(r[3], row) for r in self.rules(machine))

    def pair_view(self) -> PairView:
        return self.engine.view(PairView)

    def admin_view(self) -> PeerAdminView:
        return self.engine.view(PeerAdminView)

    def db_text(self) -> str:
        """Вся база текстом (для «секрета нет нигде в базе»)."""
        return "\n".join(self.kernel.conn().iterdump())

    def pair_events(self) -> list[tuple[str, str]]:
        return [k for k in self.events.kinds() if k[0].startswith("evt_reservePair_")]

    def live_memory(self) -> Any:
        """Память сопряжения процесса (секреты) — как есть; нет — `None`. Срок её жизни чтениями договора не виден
        (после закрытия приглашения они и так пусты), поэтому стенд смотрит в сам объект памяти."""
        return self.pairing._drop._c.memory.now()

    # ── сценарий ─────────────────────────────────────────────────────────────
    def set(self, who: Any, op: str, value: Any) -> "Rig":
        who.reset(op).answer(op, value)
        return self

    def view_put(self, key: str, **kw: Any) -> None:
        self.views[key] = replace(self.views[key], **kw)

    def st_in(self, st: Any) -> None:
        """`st` второй стороны, как его ведёт сеанс: последнее `st` — в проекцию сессии (по ней снимок фактов `pair`
        считает направления), затем слово подпакету."""
        self.view_put("session", up=True, peer_st=st)
        self.pairing.word_in(st, sid=SID)

    def seen_from(self, addr: str, *, port: int = 51999) -> None:
        """Ядро видит вторую сторону линка приглашения с этого адреса (рукопожатие было)."""
        self.set(self.link_live, "link_live",
                 LinkSeen(handshake=self.clock.moment(), rx=0, tx=0, endpoint=f"{addr}:{port}"))

    def away(self) -> None:
        self.view_put("out", state=AWAY_OUT)

    def hosting(self) -> None:
        self.view_put("in", state=HOSTING_IN)

    def seed_peer(self, *, role: str = "inviter", name: str = "Beta") -> Any:
        """Строка пары записана (сервер «уже в паре» для проверок до линка)."""
        with self.kernel.tx(immediate=True, owner="reserve") as cur:
            return self.store.peer_new(cur, name=name, host=PEER_HOST, link="awgp0", cidr=PAIR_CIDR,
                                       pair_port=PAIR_PORT, peer_port=PEER_LINK_PORT, role=role, bot="beta_bot")

    def ask_pair_ok(self) -> list[Any]:
        """Тело `pair_ok` после верного кода; не сказано само — просьбой сессии `word:pair_ok_body`."""
        self.drain()
        if not self.said_of(words.PairOk):
            self.engine.send("pair", Event("word:pair_ok_body"))
            self.drain()
        return self.said_of(words.PairOk)

    def rebuild(self) -> "Rig":
        """Процесс перезапущен: новый движок, новые `Pairing`, `PeerAdmin` и ключи над той же базой и теми же
        соседями (память сопряжения — пуста)."""
        self.engine = _engine(self)
        self.keys = build_keys(self)
        _toys(self)
        _assemble(self)
        return self


def _engine(rig: Rig) -> Machines:
    return Machines(rig.kernel, rig.clock.clock, rig.events, lambda: "boot-1", monotonic=rig.clock.monotonic)


def _toy(rig: Rig, key: str, state: str, kind: type) -> None:
    spec = MachineSpec(key=key, states=(state,), events=(), table=(), facts=lambda cur: {},
                       initial=initial(key, state), data=Data)
    view = _view_of(rig, key, kind)
    rig.engine.register(spec, view=view)


def _view_of(rig: Rig, key: str, kind: type) -> Callable[..., Any]:
    def view(row: Any) -> Any:
        return rig.views[key]
    view.__annotations__ = {"row": object, "return": kind}
    return view


_TOYS = (("session", "down", SessionView), ("jrn_meta", "holder", JrnView), ("out", "home", OutView),
         ("back", "idle", BackView), ("in", "idle", InView), ("right", "mine", RightView),
         ("record", "idle", RecordView), ("quorum_lead", "off", LeadView), ("quorum_cand", "off", CandView),
         ("guest", "idle", GuestHostView))


def _toys(rig: Rig) -> None:
    for key, state, kind in _TOYS:
        _toy(rig, key, state, kind)

    def say(effect: object, key: str) -> Event:
        word = getattr(effect, "word")
        rig.said.append(word)
        return Event("effect:pair_said", str(getattr(word, "KIND", "")))
    rig.engine.executor(PairSay, say)

    def zone_run(effect: object, key: str) -> Any:
        return rig.zone.execute(getattr(effect, "op", effect), key)
    for kind in (zone_model.ZoneWipe, zone_model.ZoneLinksDrop, zone_model.ZoneTeardown, zone_model.ZoneGuestStop):
        rig.engine.executor(kind, zone_run)


def build_keys(rig: Rig) -> Any:
    from awgbot.agent.reserve.pair.keys import build as keys_build     # лениво: сбор не зависит от тела
    return keys_build.build(rig.kernel, rig.state, rig.host, rig.store, rig.clock.clock, guest_k=None)


def _assemble(rig: Rig) -> None:
    from awgbot.agent.reserve.pair import build as pair_build           # лениво: сбор не зависит от тела

    def say(word: Any) -> bool:
        if not rig.session_up:
            return False
        rig.said.append(word)
        return True
    rig.pairing, rig.peer_admin = pair_build.build(
        rig.engine, rig.kernel, rig.store, rig.compat, rig.keys, rig.host, rig.identity, rig.telegram, rig.conf,
        rig.configs, rig.slots, rig.zone, rig.rfpeer, rig.clock.clock, firewall=rig.firewall, say=say,
        base_line=rig.base_line, leftovers=tuple(rig.leftovers), link_live=rig.link_live)
    rig.engine.start()


def participant(subject: str, pid: int, roles: list[str], moment: str, handle: str = "") -> Participant:
    b = Binding(provider="telegram", subject=subject, label="", handle=handle, seen_at=None, seen_by=None,
                created_at=moment)
    return Participant(id=pid, name="", roles=roles, bindings=[b], chat=b)


def subjects(bindings: Any) -> list[str]:
    return [str(getattr(b, "subject", "")) for b in (bindings or [])]


def _fakes(rig: Rig, role: str) -> None:
    moment = rig.clock.moment()
    host = rig.host
    host.answer("stage", PairStaged(ran=Ran(end="ok", how="staged"),
                                    keys=PairKeys(self_pub=INV_SELF_PUB, peer_pub=INV_PEER_PUB,
                                                  peer_priv=INV_PEER_PRIV, psk=None, obf=OBF)))
    host.answer("rekey_stage", PairStaged(ran=Ran(end="ok", how="staged"),
                                          keys=PairKeys(self_pub=NEW_SELF_PUB, peer_pub=NEW_PEER_PUB,
                                                        peer_priv=NEW_PEER_PRIV, psk=NEW_PSK, obf=OBF)))
    for op in ("join", "peer_put", "endpoint_put", "rekey", "rollback"):
        host.answer(op, None)
    host.answer("state", PairState(conf=True, up=True, stamp=None, endpoint=None, rekey=False))
    # у пригласившего в конфиге линка — свой закрытый ключ, у принявшего — ключ из строки приглашения
    host.answer("keys", PairSecret(psk=None, priv=INV_SELF_PRIV if role == "inviter" else INV_PEER_PRIV))

    admin = participant(ADMIN_SUBJECT, 1, ["admin"], moment, "admin_one")
    rig.identity.answer("admin", admin)
    rig.identity.answer("peer_admin", None)

    def put(bindings: Any) -> Participant | None:
        names = subjects(bindings)
        if not names:
            return None
        if ADMIN_SUBJECT in names:
            return replace(admin, roles=["admin", "peer_admin"])
        return participant(names[0], 2, ["peer_admin"], moment)
    rig.identity.answer_with("peer_admin_put", put)
    rig.telegram.answer("adapter", Adapter(on=True, number=7000001, handle="alpha_bot", name="Alpha"))
    rig.configs.answer("own_host", OWN_HOST)
    rig.configs.answer("server_name", "Alpha")
    rig.slots.answer("list", [Slot(id=1, device=1, name="gw1", label="", link="awg1", preferred=True, lan_mode=False,
                                   lan_subnets=[], replacing=False, usable=True, created_at=moment)])
    rig.zone.answer_with("execute", lambda op, key: Event(zone_model.EV_OK, zone_model.ZoneDone(op=_zone_op(op))))
    rig.rfpeer.answer("drop", None)
    rig.firewall.answer("sync", "ok")
    rig.compat.answer_with("mine", lambda db_bytes=0: rig.mine)
    rig.compat.answer_with("peer", lambda st, version, line: Side(
        me=False, name=(st.name if st else ""), version=version or (st.version if st else ""), line=line,
        ready=bool(st and st.ready), gw=bool(st and st.gw), gen=(st.gen if st else 0), ports=(st.ports if st else ())))
    rig.compat.answer_with("direction", lambda src, dst, pkg_fresh=True: rig.direction(src, dst))
    rig.compat.answer_with("release", lambda peer_line: None if not peer_line or peer_line == LINE
                           else (newer(peer_line), "me" if newer(peer_line) != LINE else "peer"))
    rig.compat.answer("zone_lack", None)
    rig.compat.answer("after", None)


_ZONE_OPS = {"ZoneWipe": "wipe", "ZoneLinksDrop": "links_drop", "ZoneTeardown": "teardown",
             "ZoneGuestStop": "guest_stop"}


def _zone_op(op: object) -> str:
    return _ZONE_OPS.get(type(op).__name__, "wipe")


def newer(line: str) -> str:
    """Старшая из двух линий."""
    return max(line, LINE, key=lambda v: tuple(int(x) for x in v.split(".")))


def _schema(kernel: Kernel) -> None:
    from awgbot.agent.reserve.pair.store.schema import TABLES as PAIR_TABLES
    with kernel.tx(immediate=True) as cur:
        for table in (*fsm_store.TABLES, *PAIR_TABLES):
            for statement in table.statements:
                cur.execute(statement)


def make(tmp_path: Path, *, role: str = "inviter", name: str = "a", settings: dict[str, object] | None = None,
         clock: FakeClock | None = None, build: bool = True, base_line: str | None = None) -> Rig:
    """Одна сторона пары над своей временной базой. `role` — кем стенд будет в сопряжении (от этого — ключ линка
    в ответе стороны хоста); `base_line` — линия своей базы (именованный аргумент сборки; `None` — его нет)."""
    base = tmp_path / name
    base.mkdir(parents=True, exist_ok=True)
    kernel = kernel_db(base / "pair.db")
    _schema(kernel)
    clock = clock or FakeClock()
    events = EventLog("reserve", kernel=kernel)
    from awgbot.agent.reserve.pair.store import build as store_build
    rig = Rig(tmp_path=base, name=name, kernel=kernel, clock=clock, events=events,
              conf=DictConf(DECLARED, {**SETTINGS, **(settings or {})}),
              state=State(kernel, "st_reserve", owner="reserve", strict=True, clock=clock.clock),
              store=store_build.build(kernel), keys=None, host=fake(PairHost), identity=fake(identity_api.Api),
              telegram=fake(tg_api.Api), configs=fake(configs_api.Api), slots=fake(slots_api.Api), zone=fake(Zone),
              rfpeer=fake(RfPeer), firewall=fake(fw_api.Api), compat=fake(Compat), engine=None)
    rig.engine = _engine(rig)
    _fakes(rig, role)
    rig.keys = build_keys(rig)
    _toys(rig)
    from awgbot.agent.reserve.pair.needs import BaseLine, LinkLive, Unpaired   # лениво: сбор не зависит от тела
    rig.link_live = fake(LinkLive).answer("link_live", LinkSeen(handshake=None, rx=0, tx=0, endpoint=None))
    if base_line is not None:
        rig.base_line = fake(BaseLine).answer("line", base_line)

    def left(cur: Any) -> None:
        for key in LEFT_KEYS:                            # тем же потоком в транзакции вызывающего — с её фиксацией
            rig.state.delete(key)
    rig.leftovers = [fake(Unpaired, "package").answer_with("unpaired", left),
                     fake(Unpaired, "quorum").answer("unpaired", None)]
    if build:
        _assemble(rig)
    return rig


def unix(moment: str) -> int:
    return int(datetime.fromisoformat(moment).timestamp())


def rand_hex16() -> str:
    return secrets.token_hex(8)


def net30(addr: str) -> str:
    return str(ipaddress.IPv4Network(f"{addr}/30", strict=False))


# вторая сторона на проводе и ходы сопряжения — отдельным файлом (импорт в конце: имена выше уже определены)
from ._peer import (TestAcceptor, TestInviter, link_acceptor, link_inviter, peer_st,  # noqa: E402
                    to_acceptor_connected, to_accepted, to_connected)

__all__ = ["ACCEPTOR4", "ADMIN_SUBJECT", "CHANNEL_PORT", "INVITER4", "INV_PEER_PRIV", "INV_PEER_PUB", "INV_SELF_PUB",
           "LEFT_KEYS", "LINE", "MY_DESC", "NEW_PEER_PRIV", "NEW_PSK", "NEW_SELF_PUB", "OTHER_LINE", "OWN_HOST",
           "PAIR_CIDR", "PAIR_PORT", "PEER_DESC", "PEER_HOST", "PEER_LINK_PORT", "PEER_SUBJECT", "PEER_SUBJECT2", "Rig", "SID",
           "SID2", "TestAcceptor", "TestInviter", "VERSION", "is_row", "link_acceptor", "link_inviter", "make",
           "net30", "peer_st", "rand_hex16", "refusal_code", "rid", "subjects", "to_acceptor_connected",
           "to_accepted", "to_connected", "unix"]
