"""Тест-строки таблицы автомата `pair`: каждая строка целевой таблицы, вошедшая в таблицу, — из названного состояния
на названном событии при выполненной охране даёт названное состояние, действия и события каталога; строки, делящие
«состояние, событие», различаются охранами. Таблица берётся из модуля, подпакет не собирается."""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.reserve.fsm.table import Due, Event, Host, Row
from awgbot.agent.reserve.pair import table as T
from awgbot.agent.reserve.pair.facts import NO_SESSION, Facts
from awgbot.agent.reserve.pair.model import (PAIR_STATES, Abort, Cancel, CodeTry, Joined, LineSeen, LinkDone,
                                             LinkRollback, Linked, PairData, PairFacts, Staged)
from awgbot.agent.reserve.pair.store.model import Invitation, Peer
from awgbot.agent.reserve.res.model import Direction
from awgbot.agent.wire.pair.st import St, StJrn, StJrnMine
from awgbot.agent.wire.pair.words import PairAdmin, PairEph, PairHello, PairWrong
from awgbot.core.link.model import PairLink
from awgbot.proto.release import LINE

from ._rows import LATER, NOW, acts, emitted, fire, in_catalog, row, table_shape, which

# ── перечни строк ────────────────────────────────────────────────────────────
# строки целевой таблицы, вошедшие правилом под своим номером
ENTERED = {"pair.T01", "pair.T02", "pair.T05", "pair.T07", "pair.T08", "pair.T09", "pair.T11", "pair.T13", "pair.T14",
           "pair.T16", "pair.T17", "pair.T18", "pair.T19", "pair.T21", "pair.T22", "pair.T23", "pair.T24", "pair.T25",
           "pair.T26", "pair.T28", "pair.T29", "pair.T31", "pair.T32", "pair.T33", "pair.T37", "pair.T39"}
# строка целевой таблицы, вошедшая другим событием (буква — то же правило другим событием)
RENAMED = {"pair.T20": "pair.T20n"}
# строки целевой таблицы, правилом не ставшие: отказы до записи, номера сообщений бота, ключи переезда
LEFT_OUT = {"pair.T03", "pair.T04", "pair.T06", "pair.T10", "pair.T12", "pair.T15", "pair.T27", "pair.T30",
            "pair.T34", "pair.T35", "pair.T36", "pair.T38", "pair.T40", "pair.T41", "pair.T42", "pair.T43",
            "pair.T44", "pair.T45", "pair.T46a", "pair.T46b", "pair.T47", "pair.T48", "pair.T49"}
# строки сверх целевой таблицы
EXTRA = {"pair.T05r", "pair.T05d", "pair.T13r", "pair.T16r", "pair.N01", "pair.N02", "pair.T17b", "pair.T25e",
         "pair.T31t", "pair.T37r", "pair.T37d"}
TARGET_ROWS = 50

# ── заготовки ────────────────────────────────────────────────────────────────
ID, ID2 = "0123456789abcdef", "fedcba9876543210"
TOKEN, PRIV, SEALED = "AWGP1.DUMMY-TOKEN", "DUMMY-PRIV", "DUMMY-SEALED"
PRINT = "ab" * 32
P = "evt_reservePair_invite_progress"
REFUSED, ROLL = "say:pair_refused", "host:LinkRollback"
DROP = ["host:ZoneLinksDrop", ROLL]
ON = Direction(ok=True)
OFF = Direction(ok=False, why="release", side="peer", need="99.0.0")
PEER = Peer(name="beta", host="198.51.100.7", link="awgp0", cidr="192.0.2.0/30", pair_port=51820,  # type: ignore[arg-type]
            peer_port=51821, role="inviter", bot="beta_bot", created=NOW)
# линк приглашения (в данных строки — с приглашения или подключения) и линк пары (по строке пары)
INV_LINK = PairLink(iface="awgpair", net="192.0.2.4/30", port=51820, pair_id=ID)  # type: ignore[arg-type]
PAIR_LINK = PairLink(iface="awgp0", net="192.0.2.0/30", port=51820)  # type: ignore[arg-type]
SEEN, SEEN2 = "203.0.113.9", "203.0.113.10"                # адреса, с которых ядро видит подключившегося
EPH = PairEph(eph="cd" * 32, name="alpha", version="5.0.0", line=LINE, gen=2, ports=(443,), bot="alpha_bot", gw=True)
HELLO = PairHello(pair=ID, eph="ef" * 32, name="beta", version="5.0.0", line=LINE, gen=2, ports=(443,),
                  bot="beta_bot", gw=True)
LINKED = Linked(peer="beta", host="198.51.100.7", bot="beta_bot", version="5.0.0", line=LINE, peer_port=51821)
STAGED = Staged(id=ID2, expires=LATER, token=TOKEN, peer_priv=PRIV)
JOINED = Joined(id=ID2, expires=LATER, host="203.0.113.5", port=51820, version="5.0.0", line=LINE, rf_via_mine=False,
                link=replace(INV_LINK, pair_id=ID2))
APART = LineSeen(version="99.0.1", line="99.0.0")
ISSUE, JOIN = Event("button:invite_issue", STAGED), Event("button:accept_go", JOINED)
HELLO_EV, TICK = Event("word:pair_hello", HELLO), Event("tick:invite")
ROLLED = Event("effect:link", LinkDone(op="rollback", ok=True))
STUCK = Event("effect:link", LinkDone(op="rollback", ok=False, code="link_down"))   # линк не снялся
RIGHT, WRONG = Event("button:pair_code", CodeTry(ok=True)), Event("button:pair_code", CodeTry(ok=False))


def fx(**kw: object) -> Facts:
    """Снимок фактов, при котором охраны проходят; именованные поля — отличия."""
    base = PairFacts(peer=None, live=True, expired=False, confirm_due=False, session=NO_SESSION, ready=True,
                     own_host=True, gw=True, tg=True, out=ON, inn=ON, away=False, hosting=False, jrn="holder")
    own = {k: kw.pop(k) for k in tuple(kw) if k in PairFacts.__dataclass_fields__}
    top = Facts(base=replace(base, **own), now=NOW, near=frozenset(), sid="s1", code=True,  # type: ignore[arg-type]
                eph_print=PRINT, eph=EPH, admin=PairAdmin(sealed="DUMMY"), base_line="L1",
                close_due=Due(at=LATER, mono=1.0, boot="b1"), zone=False, port=51820, addr="")
    return replace(top, **kw)  # type: ignore[arg-type]


def inv(role: str = "inviter", state: str = "waiting", **kw: object) -> Invitation:
    secret = {"token": TOKEN, "peer_priv": PRIV} if role == "inviter" else {}
    return Invitation(**{"id": ID, "role": role, "state": state, "expires": LATER, **secret, **kw})  # type: ignore[arg-type]


def at(state: str, role: str = "inviter", step: str = "", link: PairLink | None = INV_LINK, **kw: object) -> Row:
    return row("pair", state, PairData(invite=inv(role, state, **kw), link=link), step=step)


def linked(**kw: object) -> Row:
    kept = inv(state="accepted", token="", peer_priv="")
    return row("pair", "linked", PairData(invite=kept, linked=NOW, **kw))  # type: ignore[arg-type]


def st(line: str = "") -> St:
    """Слово `st`, от которого таблице нужна только линия базы второй стороны."""
    word = object.__new__(St)
    jrn = StJrn(on=True, mine=StJrnMine(line=line, e=1, holder="self", applied=0, acked=0)) if line else None
    object.__setattr__(word, "jrn", jrn)
    return word


NONE = row("pair", "none", PairData())
GONE = row("pair", "none", PairData(link=PAIR_LINK), step="gone")
ACC = "acceptor"

# (строка, исходная строка автомата, событие, факты, состояние после, действия, события каталога)
CASES = [
    ("pair.T01", NONE, ISSUE, fx(), "waiting", [], []),
    ("pair.T02", at("connected", sessions=2), ISSUE, fx(), "waiting", [], []),
    ("pair.T05", at("waiting"), Event("button:invite_cancel", Cancel(id=ID)), fx(), "closing", [REFUSED, ROLL], []),
    ("pair.T05", at("connected", ACC), Event("button:invite_cancel", Cancel()), fx(), "closing", [ROLL], []),
    ("pair.T05", at("accepted"), Event("button:invite_cancel", Cancel(why="nogw")), fx(), "closing",
     [REFUSED, ROLL], [(P, "refused")]),
    ("pair.T05r", at("closing"), ROLLED, fx(), "none", [], []),
    ("pair.T05r", at("closing", ACC), STUCK, fx(), "none", [], []),
    ("pair.T05d", at("closing"), Event("due"), fx(), "none", [ROLL], []),
    ("pair.T07", at("waiting"), TICK, fx(expired=True), "closing", [REFUSED, ROLL], [(P, "expired")]),
    ("pair.T07", at("connected", ACC), TICK, fx(expired=True), "closing", [ROLL], [(P, "expired")]),
    ("pair.T08", NONE, JOIN, fx(), "waiting", [], []),
    ("pair.T09", at("waiting"), JOIN, fx(), "waiting", [], []),
    ("pair.T11", at("waiting", ACC), Event("word:accept_eph", EPH), fx(), "connected", [], [(P, "connected")]),
    ("pair.T11", at("connected", ACC), Event("word:accept_eph", EPH), fx(), "connected", [], [(P, "connected")]),
    ("pair.T13", at("connected", ACC), Event("word:accept_ok"), fx(), "connected",
     ["say:pair_admin", "host:LinkPeerPut"], []),
    ("pair.T14", at("connected", ACC), Event("word:accept_commit", LINKED), fx(), "linked", [],
     [("evt_reservePair_paired", "")]),
    ("pair.T13r", at("connected", ACC), Event("effect:link", LinkDone(op="peer_put", ok=False, code="link_down")),
     fx(), "closing", [ROLL], [(P, "refused")]),
    ("pair.T13r", at("connected", ACC), Event("effect:link", LinkDone(op="peer_put", ok=False, code="no_memory")),
     fx(live=False), "closing", [ROLL], [(P, "refused")]),
    ("pair.T16", at("connected", ACC), Event("word:accept_abort", Abort(why="refused", code="expired")), fx(),
     "closing", [ROLL], [(P, "refused")]),
    ("pair.T16", at("waiting", ACC), Event("word:accept_abort", Abort(why="same_base")), fx(), "closing",
     [REFUSED, ROLL], [(P, "refused")]),
    ("pair.T16r", at("waiting", ACC), Event("word:need_release", APART), fx(), "closing", [ROLL], [(P, "refused")]),
    ("pair.N01", at("waiting", ACC), Event("session:unreachable"), fx(), "waiting", [], [(P, "waiting")]),
    ("pair.N02", at("connected", ACC), Event("word:accept_wrong", PairWrong(left=2)), fx(), "connected", [],
     [(P, "wrong")]),
    ("pair.T17", at("waiting"), HELLO_EV, fx(), "connected", ["say:pair_eph"], [(P, "connected")]),
    ("pair.T18", at("connected", sessions=1), HELLO_EV, fx(), "connected", ["say:pair_eph"], [(P, "connected")]),
    ("pair.T18", at("accepted", eph=PRINT), HELLO_EV, fx(), "accepted", ["say:pair_eph"], [(P, "connected")]),
    ("pair.T17", at("waiting"), HELLO_EV, fx(addr=SEEN), "connected", ["say:pair_eph"], [(P, "connected")]),
    ("pair.T18", at("connected", sessions=1, endpoints=(SEEN,)), HELLO_EV, fx(addr=SEEN2), "connected",
     ["say:pair_eph"], [(P, "connected")]),
    ("pair.T19", at("waiting"), HELLO_EV, fx(expired=True), "closing", [REFUSED, ROLL], [(P, "expired")]),
    ("pair.T17b", at("waiting"), Event("word:pair_hello", replace(HELLO, pair=ID2)), fx(), "waiting", [REFUSED], []),
    ("pair.T20n", at("connected"), Event("word:need_release", APART), fx(), "connected", [],
     [(P, "refused_release")]),
    ("pair.T21", at("connected", step="s1"), RIGHT, fx(), "accepted", [], []),
    ("pair.T22", at("connected", attempts=1), WRONG, fx(), "connected", ["say:pair_wrong"], []),
    ("pair.T23", at("connected", attempts=2), WRONG, fx(), "closing", [REFUSED, ROLL], []),
    ("pair.T24", at("connected"), RIGHT, fx(expired=True), "closing", [REFUSED, ROLL], [(P, "expired")]),
    ("pair.T25", at("accepted"), Event("word:pair_ok_body"), fx(), "accepted", ["host:LinkRekeyStage"], []),
    ("pair.T25e", at("accepted"), Event("effect:link", LinkDone(op="rekey_stage", ok=True, pub="12" * 32)), fx(),
     "accepted", [], []),
    ("pair.T26", at("accepted"), Event("word:pair_admin", LINKED), fx(), "linked",
     ["host:LinkRekey:commit", "host:LinkRekey:drop"], [("evt_reservePair_paired", "")]),
    ("pair.T28", linked(), Event("session:opened"), fx(peer=PEER), "linked", [], []),
    ("pair.T29", linked(), Event("tick:pair_confirm"), fx(peer=PEER, confirm_due=True), "none", DROP,
     [("evt_reservePair_unconfirmed", "")]),
    ("pair.T31", linked(), Event("word:st", st()), fx(peer=PEER), "linked", [], []),
    ("pair.T31", linked(), Event("word:st", st()), fx(peer=PEER, out=OFF), "linked", [],
     [("evt_reservePair_direction_off", "")]),
    ("pair.T32", linked(), Event("word:st", st("L1")), fx(peer=PEER), "linked", [],
     [("evt_reservePair_same_base", "")]),
    ("pair.T33", linked(off=("out",)), Event("word:st", st()), fx(peer=PEER), "linked", [],
     [("evt_reservePair_direction_on", "")]),
    ("pair.T31t", linked(), TICK, fx(peer=PEER, inn=OFF), "linked", [], [("evt_reservePair_direction_off", "")]),
    ("pair.T37", linked(), Event("button:unpair", "button"), fx(peer=PEER), "none", DROP,
     [("evt_reservePair_unpaired", "")]),
    ("pair.T37", linked(), Event("button:unpair", "terminal"), fx(peer=PEER, zone=True), "none",
     ["host:ZoneTeardown", "host:ZoneWipe"] + DROP, [("evt_reservePair_unpaired", "")]),
    ("pair.T39", linked(), Event("word:peer_gone"), fx(peer=PEER), "none", DROP, [("evt_reservePair_unpaired", "")]),
    ("pair.T37r", GONE, ROLLED, fx(), "none", [], []),
    ("pair.T37r", GONE, STUCK, fx(), "none", [], []),
    ("pair.T37d", GONE, Event("due"), fx(), "none", [ROLL], []),
]
IDS = [f"{i:02d}-{c[0]}" for i, c in enumerate(CASES)]


@pytest.mark.parametrize("rid, r, ev, f, dst, effects, emits", CASES, ids=IDS)
def test_row(rid: str, r: Row, ev: Event, f: Facts, dst: str, effects: list[str],
             emits: list[tuple[str, str]]) -> None:
    assert which(T.TABLE, r, ev, f) == rid
    nxt = fire(T.TABLE, r, ev, f)
    assert nxt.row.state == dst
    assert acts(nxt) == effects
    assert emitted(nxt) == emits
    want = PAIR_LINK if r.state == "linked" or r.step == "gone" else INV_LINK
    down = [e.op.link for e in nxt.effects if isinstance(e, Host) and isinstance(e.op, LinkRollback)]
    assert down == [want] * effects.count(ROLL), "действие снятия называет не тот линк"
    if nxt.row.state == "closing" or nxt.row.step == "gone":
        assert nxt.row.data.link == want, "повтору снятия по сроку не из чего взять линк"
    for e in nxt.emits:
        in_catalog(e)
        assert e.fields["invite" if e.kind == P else "peer"]


@pytest.mark.parametrize("rid, r, ev, f, dst, effects, emits", CASES, ids=IDS)
def test_row_keeps_pairing_secrets_out(rid: str, r: Row, ev: Event, f: Facts, dst: str, effects: list[str],
                                       emits: list[tuple[str, str]]) -> None:
    nxt = fire(T.TABLE, r, ev, f)
    out = repr((nxt.effects, nxt.emits, nxt.sends))
    for secret in (TOKEN, PRIV, SEALED):
        assert secret not in out
    if dst in ("linked", "none"):
        assert TOKEN not in repr(nxt.row) and PRIV not in repr(nxt.row)


# ── охраны: строки, делящие «состояние, событие», и отказы ───────────────────
GUARDS = [
    ("ключи из pair_ok встали — исход без правила", at("connected", ACC),
     Event("effect:link", LinkDone(op="peer_put", ok=True)), fx(), ""),
    ("исход ключей из pair_ok после пары", linked(), Event("effect:link", LinkDone(op="peer_put", ok=True)), fx(), ""),
    ("отказ чужого шага у принявшего", at("connected", ACC),
     Event("effect:link", LinkDone(op="rollback", ok=False, code="link_down")), fx(), ""),
    ("отказ ключей из pair_ok не у принявшего", at("connected"),
     Event("effect:link", LinkDone(op="peer_put", ok=False, code="link_down")), fx(), ""),
    ("приглашение при паре", NONE, ISSUE, fx(peer=PEER), ""),
    ("приглашение без готовности", NONE, ISSUE, fx(ready=False), ""),
    ("приглашение без своего адреса", NONE, ISSUE, fx(own_host=False), ""),
    ("приглашение без Telegram", NONE, ISSUE, fx(tg=False), ""),
    ("приглашение, пока прежняя пара снимается", GONE, ISSUE, fx(), ""),
    ("новое приглашение поверх без готовности", at("waiting"), ISSUE, fx(ready=False), ""),
    ("подключение без своего адреса", NONE, JOIN, fx(own_host=False), "pair.T08"),
    ("подключение без Telegram", NONE, JOIN, fx(tg=False), ""),
    ("подключение при паре", at("waiting"), JOIN, fx(peer=PEER), ""),
    ("отмена чужого номера", at("waiting"), Event("button:invite_cancel", Cancel(id=ID2)), fx(), ""),
    ("отмена без приглашения", NONE, Event("button:invite_cancel", Cancel()), fx(), ""),
    ("отмена закрывающегося", at("closing"), Event("button:invite_cancel", Cancel()), fx(), ""),
    ("такт до срока", at("waiting"), TICK, fx(), ""),
    ("такт при паре без смены направлений", linked(), TICK, fx(peer=PEER), ""),
    ("hello принявшему", at("waiting", ACC), HELLO_EV, fx(), ""),
    ("hello без шлюзов у обоих", at("waiting"), Event("word:pair_hello", replace(HELLO, gw=False)), fx(gw=False), ""),
    ("hello со шлюзом только у меня", at("waiting"), Event("word:pair_hello", replace(HELLO, gw=False)), fx(),
     "pair.T17"),
    ("hello сверх числа сессий", at("connected", sessions=10), HELLO_EV, fx(), "pair.T17b"),
    ("hello после кода другим ключом", at("accepted", eph="00" * 32), HELLO_EV, fx(), "pair.T17b"),
    ("hello без разового ключа в памяти", at("waiting"), HELLO_EV, fx(eph=None), "pair.T17b"),
    ("hello чужого номера после срока", at("waiting"), Event("word:pair_hello", replace(HELLO, pair=ID2)),
     fx(expired=True), ""),
    ("need_release пригласившему", at("waiting"), Event("word:need_release", APART), fx(), "pair.T20n"),
    ("need_release принявшему", at("connected", ACC), Event("word:need_release", APART), fx(), "pair.T16r"),
    ("первый неверный код", at("connected"), WRONG, fx(), "pair.T22"),
    ("третий неверный код", at("connected", attempts=2), WRONG, fx(), "pair.T23"),
    ("неверный код после срока", at("connected", attempts=2), WRONG, fx(expired=True), "pair.T24"),
    ("код до подключения", at("waiting"), RIGHT, fx(), ""),
    ("код принявшему", at("connected", ACC), RIGHT, fx(), ""),
    ("eph без кода в памяти", at("waiting", ACC), Event("word:accept_eph", EPH), fx(code=False), ""),
    ("eph пригласившему", at("waiting"), Event("word:accept_eph", EPH), fx(), ""),
    ("pair_ok без ответа в памяти", at("connected", ACC), Event("word:accept_ok"), fx(admin=None), ""),
    ("пара у принявшего без памяти", at("connected", ACC), Event("word:accept_commit", LINKED), fx(live=False), ""),
    ("пара у пригласившего без памяти", at("accepted"), Event("word:pair_admin", LINKED), fx(live=False), ""),
    ("pair_admin до кода", at("connected"), Event("word:pair_admin", LINKED), fx(), ""),
    ("тело pair_ok без кода в памяти", at("accepted"), Event("word:pair_ok_body"), fx(code=False), ""),
    ("ключи к pair_ok не выпущены", at("accepted"), Event("effect:link", LinkDone(op="rekey_stage", ok=False)),
     fx(), ""),
    ("снятие линка не при закрытии", at("accepted"), ROLLED, fx(), ""),
    ("исход других ключей при закрытии", at("closing"), Event("effect:link", LinkDone(op="rekey", ok=True)), fx(),
     ""),
    ("сессия при подтверждённой паре", linked(confirmed=True), Event("session:opened"), fx(peer=PEER), ""),
    ("подтверждение до срока", linked(), Event("tick:pair_confirm"), fx(peer=PEER), ""),
    ("неподтверждённая, мои у второго", linked(), Event("tick:pair_confirm"),
     fx(peer=PEER, confirm_due=True, away=True), ""),
    ("неподтверждённая, его у меня", linked(), Event("tick:pair_confirm"),
     fx(peer=PEER, confirm_due=True, hosting=True), ""),
    ("удаление, мои у второго", linked(), Event("button:unpair", "button"), fx(peer=PEER, away=True), ""),
    ("удаление, его у меня", linked(), Event("button:unpair", "button"), fx(peer=PEER, hosting=True), ""),
    ("удаление без пары", NONE, Event("button:unpair", "button"), fx(), ""),
    ("gone посреди переезда", linked(), Event("word:peer_gone"), fx(peer=PEER, hosting=True), ""),
    ("st без строки пары", linked(), Event("word:st", st()), fx(), ""),
    ("одна база уже сказана", linked(same_base=True, same_base_told=True), Event("word:st", st("L1")), fx(peer=PEER),
     "pair.T31"),
    ("ещё одно направление выключилось", linked(off=("out",)), Event("word:st", st()),
     fx(peer=PEER, out=OFF, inn=OFF), "pair.T31"),
]


@pytest.mark.parametrize("name, r, ev, f, rid", GUARDS, ids=[g[0] for g in GUARDS])
def test_guard(name: str, r: Row, ev: Event, f: Facts, rid: str) -> None:
    assert which(T.TABLE, r, ev, f) == rid


# ── существенные поля итогов ─────────────────────────────────────────────────
def data(r: Row, ev: Event, f: Facts) -> PairData:
    got = fire(T.TABLE, r, ev, f).row.data
    assert isinstance(got, PairData)
    return got


def test_issue_replaces_invitation() -> None:
    new = data(at("connected", sessions=2, peer="x", attempts=1), ISSUE, fx()).invite
    assert new is not None
    assert (new.id, new.role, new.state, new.expires, new.sessions, new.attempts, new.peer) == (
        ID2, "inviter", "waiting", LATER, 0, 0, "")


def test_join_takes_over_own_invitation() -> None:
    new = data(at("waiting"), JOIN, fx()).invite
    assert new is not None
    assert (new.id, new.role, new.state, new.token, new.peer_priv) == (ID2, "acceptor", "waiting", "", "")
    assert (new.peer_version, new.peer_line) == ("5.0.0", LINE)


def test_close_keeps_reason_and_deadline() -> None:
    nxt = fire(T.TABLE, at("accepted"), Event("button:invite_cancel", Cancel(why="nogw")), fx())
    got = nxt.row.data.invite
    assert (got.state, got.why, nxt.row.why, nxt.row.step) == ("closing", "nogw", "nogw", "")
    assert nxt.row.due == fx().close_due
    assert nxt.emits[0].fields["reason"] == "nogw"
    done = fire(T.TABLE, nxt.row, ROLLED, fx()).row
    assert (done.state, done.due, done.data) == ("none", None, PairData())


def test_refusal_word_codes() -> None:
    def code(r: Row, ev: Event, f: Facts) -> str:
        return fire(T.TABLE, r, ev, f).effects[0].word.code

    assert code(at("waiting"), TICK, fx(expired=True)) == "expired"
    assert code(at("waiting"), HELLO_EV, fx(expired=True)) == "expired"
    assert code(at("waiting", ACC), Event("word:accept_abort", Abort(why="same_base")), fx()) == "same_base"
    assert code(at("connected", sessions=10), HELLO_EV, fx()) == "busy"
    assert code(at("waiting"), HELLO_EV, fx(eph=None)) == "form"
    assert code(at("waiting"), Event("button:invite_cancel", Cancel(id=ID)), fx()) == "cancel"
    assert code(at("accepted"), Event("button:invite_cancel", Cancel(why="nogw")), fx()) == "nogw"
    assert code(at("connected", attempts=2), WRONG, fx()) == "code"


def test_hello_counts_session_and_names_peer() -> None:
    nxt = fire(T.TABLE, at("connected", sessions=1, refused_version="4.9.0"), HELLO_EV, fx(sid="s2"))
    got = nxt.row.data.invite
    assert (got.sessions, got.peer, got.peer_bot, got.peer_line, got.refused_version) == (
        2, "beta", "beta_bot", LINE, "")
    assert nxt.row.step == "s2" and nxt.effects[0].word == EPH
    assert nxt.emits[0].fields == {"invite": ID, "peer": "beta"}
    assert not nxt.sends
    again = fire(T.TABLE, at("accepted", eph=PRINT), HELLO_EV, fx())
    assert [(s.machine, s.event.kind) for s in again.sends] == [("pair", "word:pair_ok_body")]


def test_acceptor_eph_names_inviter() -> None:
    nxt = fire(T.TABLE, at("waiting", ACC), Event("word:accept_eph", EPH), fx(sid="s3"))
    got = nxt.row.data.invite
    assert (got.state, got.peer, got.peer_bot, nxt.row.step) == ("connected", "alpha", "alpha_bot", "s3")


def test_release_refusals_name_needed_line() -> None:
    mine = fire(T.TABLE, at("connected"), Event("word:need_release", APART), fx())
    assert mine.row.data.invite.refused_version == "99.0.1"
    assert mine.emits[0].fields == {"invite": ID, "version": "99.0.1", "need": "99.0.0"}
    theirs = fire(T.TABLE, at("waiting", ACC), Event("word:need_release", APART), fx())
    assert theirs.row.data.invite.why == "release"
    assert theirs.emits[0].fields == {"invite": ID, "reason": "release", "need": "99.0.0"}
    older = fire(T.TABLE, at("waiting", ACC), Event("word:need_release", LineSeen(version="4.2.0", line="4.2.0")),
                 fx())
    assert older.emits[0].fields["need"] == LINE


def test_code_tries() -> None:
    ok = fire(T.TABLE, at("connected", step="s1"), RIGHT, fx())
    got = ok.row.data.invite
    assert (got.state, got.eph, got.accepted, ok.row.step) == ("accepted", PRINT, NOW, "s1")
    assert [(s.machine, s.event.kind) for s in ok.sends] == [("pair", "word:pair_ok_body")]
    wrong = fire(T.TABLE, at("connected"), WRONG, fx())
    assert wrong.row.data.invite.attempts == 1 and wrong.effects[0].word.left == 2
    last = fire(T.TABLE, at("connected", attempts=2), WRONG, fx())
    assert (last.row.data.invite.attempts, last.row.data.invite.why) == (3, "code")


def test_rekey_outcome_records_own_public_key_only() -> None:
    nxt = fire(T.TABLE, at("accepted"), Event("effect:link", LinkDone(op="rekey_stage", ok=True, pub="12" * 32)),
               fx())
    assert (nxt.row.data.invite.rekey.pub, nxt.row.data.invite.rekey.at) == ("12" * 32, NOW)


@pytest.mark.parametrize("r, ev", [(at("connected", ACC), Event("word:accept_commit", LINKED)),
                                   (at("accepted", rekey=None, eph=PRINT), Event("word:pair_admin", LINKED))])
def test_linked_row(r: Row, ev: Event) -> None:
    nxt = fire(T.TABLE, r, ev, fx())
    got = nxt.row.data
    assert (got.linked, got.confirmed, got.invite.id, got.invite.token, got.invite.peer_priv, got.invite.eph) == (
        NOW, False, ID, "", "", "")
    assert nxt.emits[0].fields == {"peer": "beta", "invite": ID, "bot": "beta_bot"}
    assert T.view(nxt.row).confirmed is False
    opened = fire(T.TABLE, nxt.row, Event("session:opened"), fx(peer=PEER)).row
    assert opened.data.confirmed is True and T.view(opened).confirmed is True


def test_unpair_leaves_gone_step_until_link_is_down() -> None:
    nxt = fire(T.TABLE, linked(confirmed=True, off=("out",)), Event("button:unpair", "button"), fx(peer=PEER))
    assert (nxt.row.state, nxt.row.step, nxt.row.data) == ("none", "gone", PairData(link=PAIR_LINK))
    again = fire(T.TABLE, nxt.row, Event("due"), fx())
    assert [e.op for e in again.effects] == [LinkRollback(PAIR_LINK)] == [nxt.effects[-1].op]
    assert (again.row.state, again.row.step, again.row.data) == ("none", "", PairData())
    assert nxt.row.due == fx().close_due and nxt.emits[0].fields == {"peer": "beta"}
    done = fire(T.TABLE, nxt.row, ROLLED, fx()).row
    assert (done.state, done.step, done.due) == ("none", "", None)
    assert which(T.TABLE, done, ISSUE, fx()) == "pair.T01"


def test_unconfirmed_names_invitation() -> None:
    nxt = fire(T.TABLE, linked(), Event("tick:pair_confirm"), fx(peer=PEER, confirm_due=True))
    assert nxt.emits[0].fields == {"peer": "beta", "invite": ID}


def test_direction_marks_once_per_change() -> None:
    off = fire(T.TABLE, linked(), Event("word:st", st()), fx(peer=PEER, out=OFF, inn=OFF))
    assert off.row.data.off == ("out", "inn")
    assert [e.fields["direction"] for e in off.emits] == ["out", "in"]
    assert off.emits[0].fields == {"peer": "beta", "direction": "out", "reason": "release", "side": "peer",
                                   "need": "99.0.0"}
    same = fire(T.TABLE, off.row, Event("word:st", st()), fx(peer=PEER, out=OFF, inn=OFF))
    assert same.row.data.off == ("out", "inn") and not same.emits
    back = fire(T.TABLE, off.row, Event("word:st", st()), fx(peer=PEER, out=OFF))
    assert back.row.data.off == ("out",)
    assert [(e.kind, e.fields["direction"]) for e in back.emits] == [("evt_reservePair_direction_on", "in")]
    other = Direction(ok=False, why="version_unread")
    assert not fire(T.TABLE, linked(), Event("word:st", st()), fx(peer=PEER, out=other)).emits


def test_same_base_said_once() -> None:
    first = fire(T.TABLE, linked(), Event("word:st", st("L1")), fx(peer=PEER))
    assert (first.row.data.same_base, first.row.data.same_base_told) == (True, True)
    assert not fire(T.TABLE, first.row, Event("word:st", st("L1")), fx(peer=PEER)).emits
    assert which(T.TABLE, linked(), Event("word:st", st("L2")), fx(peer=PEER)) == "pair.T31"


def test_view() -> None:
    v = T.view(at("connected", sessions=3, peer="beta"))
    assert (v.state, v.role, v.id, v.peer, v.expires, v.sessions, v.confirmed) == (
        "connected", "inviter", ID, "beta", LATER, 3, False)
    none = T.view(NONE)
    assert (none.state, none.role, none.id, none.expires, none.confirmed) == ("none", "", "", None, True)
    assert T.view(linked()).expires is None


# ── перечень строк ───────────────────────────────────────────────────────────
def test_table_lists_exactly_the_named_rows() -> None:
    table_shape(T.TABLE, PAIR_STATES, T.EVENTS)
    assert {t.id for t in T.TABLE} == ENTERED | set(RENAMED.values()) | EXTRA
    assert not (ENTERED | set(RENAMED)) & LEFT_OUT and not EXTRA & (ENTERED | LEFT_OUT)
    assert len(ENTERED) + len(RENAMED) + len(LEFT_OUT) == TARGET_ROWS


def test_every_rule_has_a_row_test() -> None:
    assert {c[0] for c in CASES} == {t.id for t in T.TABLE}


def test_refused_link_keys_close_the_acceptor_connection_with_the_link_reason() -> None:
    got = fire(T.TABLE, at("connected", ACC), Event("effect:link", LinkDone(op="peer_put", ok=False, code="no_memory")),
               fx())
    assert got.row.state == "closing" and got.row.why == "gone" and got.row.due is not None
    assert [e.fields.get("reason") for e in got.emits] == ["link"] and got.emits[0].fields.get("invite") == ID
    assert acts(got) == [ROLL], "второй стороне слова нет: линк прочь, и только"


def test_acceptor_learns_how_many_tries_are_left() -> None:
    got = fire(T.TABLE, at("connected", ACC), Event("word:accept_wrong", PairWrong(left=2)), fx())
    assert got.emits[0].fields == {"invite": ID, "left": 2}


def test_server_of_another_line_is_named_when_its_first_word_tells() -> None:
    got = fire(T.TABLE, at("connected"), Event("word:need_release", replace(APART, name="gamma")), fx())
    assert got.row.data.invite.refused_peer == "gamma"
    assert got.emits[0].fields["peer"] == "gamma"


# ── адрес подключившегося и описание линка ───────────────────────────────────
def ends(r: Row, f: Facts) -> tuple[str, ...]:
    got = data(r, HELLO_EV, f).invite
    assert got is not None
    return tuple(got.endpoints)


def test_hello_remembers_where_the_peer_came_from() -> None:
    assert ends(at("waiting"), fx(addr=SEEN)) == (SEEN,)
    assert ends(at("connected", sessions=1, endpoints=(SEEN,)), fx(addr=SEEN)) == (SEEN,), "тот же адрес — повтором"
    assert ends(at("connected", sessions=1, endpoints=(SEEN,)), fx(addr=SEEN2)) == (SEEN, SEEN2)
    assert ends(at("connected", sessions=2, endpoints=(SEEN, SEEN2)), fx(addr=SEEN)) == (SEEN, SEEN2)
    four = tuple(f"198.51.100.{n}" for n in range(1, 5))
    assert ends(at("connected", sessions=4, endpoints=four), fx(addr=SEEN)) == four[1:] + (SEEN,)
    assert ends(at("connected", sessions=1, endpoints=(SEEN,)), fx()) == (SEEN,), "неузнанный адрес стёр прежние"
    assert ends(at("waiting"), fx()) == ()


def test_join_records_the_link_it_joined_by() -> None:
    assert data(NONE, JOIN, fx()).link == JOINED.link, "описание линка подключения не легло в данные строки"


@pytest.mark.parametrize("role", ["inviter", ACC])
def test_closing_without_a_link_description_takes_nothing_down(role: str) -> None:
    """Описания линка в строке нет — снимать нечего: линк по настройкам мог бы оказаться чужим."""
    cancel = Event("button:invite_cancel", Cancel())
    got = fire(T.TABLE, at("connected", role, link=None), cancel, fx())
    assert got.row.state == "closing" and ROLL not in acts(got), "снимается линк, которого строка не знает"
    late = fire(T.TABLE, got.row, Event("due"), fx())
    assert late.row.state == "none" and not late.effects

