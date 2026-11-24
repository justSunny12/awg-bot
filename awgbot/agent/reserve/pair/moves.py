"""moves.py — итоги переходов автомата `pair` (`Transition.do`) и охраны, которые делят несколько строк: чистые функции
над строкой, событием и снимком фактов (`facts.Facts`). Часов, сети и базы здесь нет.

Шаг состояния (`Row.step`) у сопряжения — номер сессии сопряжения (`sid`): новая сессия — смена места, и движок
снимает ждущие действия прежней (слова под прежним ключом сопряжения второй стороне не уйдут). У удаления пары шаг
`gone` — линк ещё снимается: новое приглашение ждёт.

Действие снятия линка называет линк само (`LinkRollback.link`): описание линка приглашения ложится в данные строки с
приглашением или подключением, линка пары — из строки пары в миг удаления; повтор снятия по сроку несёт то же описание.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Final, cast

from awgbot.agent.reserve.fsm.table import Effect, Emit, Event, Host, Next, PairSay, Row, Send
from awgbot.agent.reserve.pair.facts import Facts
from awgbot.agent.reserve.pair.linkof import invite_link, peer_link
from awgbot.agent.reserve.pair.model import (CODE_TRIES, SESSIONS_MAX, Abort, Cancel, CodeTry, DirName, Joined,
                                             LineSeen, LinkDone, LinkPeerPut, LinkRekey, LinkRekeyStage, LinkRollback,
                                             Linked, PairData, Staged)
from awgbot.agent.reserve.pair.store.model import CloseWhy, Invitation, InviteState, Rekey
from awgbot.agent.reserve.res.model import Direction
from awgbot.agent.reserve.zone.model import ZoneLinksDrop, ZoneTeardown, ZoneWipe
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.pair.words import PairEph, PairHello, PairRefusal, PairWrong
from awgbot.agent.wire.pair.words import PairRefused as RefusedWord
from awgbot.proto.release import LINE

GONE_STEP: Final = "gone"
PAIRING: Final = ("waiting", "connected", "accepted")
ENDPOINTS_KEPT: Final = 4                # сколько последних адресов подключавшихся помнит приглашение
VERSION_WHY: Final = ("release", "older_reserve")   # направление выключила версия, а не готовность, шлюз или пакет
PROGRESS: Final = "evt_reservePair_invite_progress"
# причина закрытия → код слова `pair_refused` второй стороне
REFUSAL_WORD: Final[dict[str, PairRefusal]] = {"expired": "expired", "form": "form", "bad": "form", "busy": "busy",
                                               "gone": "busy", "sessions": "busy", "own": "own",
                                               "not_ready": "not_ready", "awg_gen": "awg_gen",
                                               "same_base": "same_base", "cancel": "cancel", "code": "code",
                                               "nogw": "nogw"}
# причина без своего кода провода: принявший должен узнать, что приглашения больше нет, а не ждать его срока
WORD_ELSE: Final[PairRefusal] = "busy"


# ── доступ к частям ──────────────────────────────────────────────────────────
def fx(f: object) -> Facts:
    assert isinstance(f, Facts)
    return f


def data(row: Row) -> PairData:
    assert isinstance(row.data, PairData)
    return row.data


def inv(row: Row) -> Invitation:
    got = data(row).invite
    assert got is not None
    return got


def role_is(row: Row, role: str) -> bool:
    got = data(row).invite
    return got is not None and got.role == role


def to(row: Row, state: str, new: PairData, *, step: str = "", why: str = "", f: Facts | None = None,
       due: bool = False) -> Row:
    return replace(row, state=state, step=step, data=new, why=why,
                   due=f.close_due if due and f is not None else None)


def progress(variant: str, invite: Invitation, **fields: object) -> Emit:
    return Emit(PROGRESS, variant, {"invite": invite.id, **{k: v for k, v in fields.items() if v not in ("", None)}})


def newer(a: str, b: str) -> str:
    """Старшая из двух линий (форма `need_release.need`)."""
    def key(v: str) -> tuple[int, ...]:
        try:
            return tuple(int(x) for x in v.split("."))
        except ValueError:
            return ()
    return max((a, b), key=key)


# ── приглашение и подключение ────────────────────────────────────────────────
def issued(row: Row, ev: Event, f: object) -> Next:
    b = ev.body
    assert isinstance(b, Staged)
    new = Invitation(id=b.id, role="inviter", state="waiting", expires=b.expires, token=b.token, peer_priv=b.peer_priv)
    return Next(row=to(row, "waiting", PairData(invite=new, link=invite_link(new, fx(f).port))))


def joined(row: Row, ev: Event, f: object) -> Next:
    b = ev.body
    assert isinstance(b, Joined)
    new = Invitation(id=b.id, role="acceptor", state="waiting", expires=b.expires, peer_version=b.version,
                     peer_line=b.line)
    return Next(row=to(row, "waiting", PairData(invite=new, link=b.link)))


def closing(row: Row, f: object, why: CloseWhy, *, say: PairRefusal | None = None, emits: tuple[Emit, ...] = (),
            attempts: int | None = None) -> Next:
    """Приглашение закрывается: слово второй стороне (`say`; `None` — слова нет), затем линк прочь — слово идёт по
    нему; строка — в `closing` до исхода снятия линка либо до срока закрытия. Линк — по описанию из данных строки;
    описания нет (строка приглашения не разобралась) — действия снятия нет: чужой линк не трогаем."""
    cur = inv(row)
    new = replace(cur, state="closing", why=why, attempts=cur.attempts if attempts is None else attempts)
    link = data(row).link
    effects: list[Effect] = []
    if say is not None:
        effects.append(PairSay(RefusedWord(code=say)))
    if link is not None:
        effects.append(Host(LinkRollback(link)))
    return Next(row=to(row, "closing", replace(data(row), invite=new), why=why, f=fx(f), due=True),
                effects=tuple(effects), emits=emits)


def said(row: Row, why: CloseWhy) -> PairRefusal | None:
    """Слово о закрытии говорит только пригласивший: принявший, снимая подключение, второй стороне не говорит
    ничего."""
    return REFUSAL_WORD.get(why, WORD_ELSE) if role_is(row, "inviter") else None


def expired(row: Row, ev: Event, f: object) -> Next:
    return closing(row, f, "expired", say=said(row, "expired"), emits=(progress("expired", inv(row)),))


def cancelled(row: Row, ev: Event, f: object) -> Next:
    b = ev.body
    assert isinstance(b, Cancel)
    emits = () if b.why in ("cancel", "code") else (progress("refused", inv(row), reason=b.why),)
    return closing(row, f, b.why, say=said(row, b.why), emits=emits)


def aborted(row: Row, ev: Event, f: object) -> Next:
    b = ev.body
    assert isinstance(b, Abort)
    why: CloseWhy = {"refused": cast(CloseWhy, b.code) if b.code in REFUSAL_WORD else "gone",
                     "same_base": "same_base", "release": "release"}[b.why]
    reason = b.code if b.why == "refused" else b.why
    return closing(row, f, why, say="same_base" if b.why == "same_base" else None,
                   emits=(progress("refused", inv(row), reason=reason),))


def apart_acceptor(row: Row, ev: Event, f: object) -> Next:
    b = ev.body
    assert isinstance(b, LineSeen)
    return closing(row, f, "release",
                   emits=(progress("refused", inv(row), reason="release", need=newer(b.line, LINE)),))


def apart_inviter(row: Row, ev: Event, f: object) -> Next:
    b = ev.body
    assert isinstance(b, LineSeen)
    new = replace(inv(row), refused_peer=b.name, refused_version=b.version)
    who: dict[str, object] = {"peer": b.name} if b.name else {}
    return Next(row=to(row, row.state, replace(data(row), invite=new), step=row.step),
                emits=(progress("refused_release", new, version=b.version, need=newer(b.line, LINE), **who),))


def closed(row: Row, ev: Event, f: object) -> Next:
    return Next(row=to(row, "none", PairData()))


def close_again(row: Row, ev: Event, f: object) -> Next:
    """Срок закрытия вышел, а линк не снят (слово не ушло — сессии нет): линк снова — тот же, по описанию из данных
    строки (на шаге `gone` строки пары уже нет), слово — уже нет."""
    link = data(row).link
    return Next(row=to(row, "none", PairData()), effects=(Host(LinkRollback(link)),) if link is not None else ())


def rollback_done(row: Row, ev: Event, f: object) -> bool:
    return isinstance(ev.body, LinkDone) and ev.body.op == "rollback"


# ── сессия сопряжения у пригласившего ────────────────────────────────────────
def hello_refusal(row: Row, ev: Event, f: object) -> PairRefusal | None:
    """Почему `pair_hello` принять нельзя, а приглашение живо (слово второй стороне); можно — `None`."""
    h, cur, x = ev.body, inv(row), fx(f)
    assert isinstance(h, PairHello)
    if h.pair != cur.id or cur.sessions >= SESSIONS_MAX:
        return "busy"
    if x.eph is None:
        return "form"
    if row.state == "accepted" and x.eph_print != cur.eph:
        return "busy"
    return None


def hello_ok(row: Row, ev: Event, f: object) -> bool:
    h = ev.body
    return (isinstance(h, PairHello) and role_is(row, "inviter") and not fx(f).base.expired
            and hello_refusal(row, ev, f) is None and (h.gw or fx(f).base.gw))


def hello(row: Row, ev: Event, f: object) -> Next:
    h, x, cur = ev.body, fx(f), inv(row)
    assert isinstance(h, PairHello) and isinstance(x.eph, PairEph)
    state: InviteState = "accepted" if row.state == "accepted" else "connected"
    ends = cur.endpoints
    if x.addr and x.addr not in ends:
        ends = (*ends, x.addr)[-ENDPOINTS_KEPT:]            # без повторов, последние: два разных — повод насторожиться
    new = replace(cur, state=state, sessions=cur.sessions + 1, peer=h.name, peer_bot=h.bot, peer_version=h.version,
                  peer_line=h.line, refused_peer="", refused_version="", endpoints=ends)
    sends = (Send("pair", Event("word:pair_ok_body")),) if state == "accepted" else ()
    return Next(row=to(row, state, replace(data(row), invite=new), step=x.sid), effects=(PairSay(x.eph),),
                emits=(progress("connected", new, peer=h.name),), sends=sends)


def hello_refused(row: Row, ev: Event, f: object) -> Next:
    code = hello_refusal(row, ev, f)
    assert code is not None
    return Next(row=row, effects=(PairSay(RefusedWord(code=code)),))


# ── код сопряжения ───────────────────────────────────────────────────────────
def code_ok(row: Row, ev: Event, f: object) -> Next:
    x = fx(f)
    new = replace(inv(row), state="accepted", eph=x.eph_print, accepted=x.now)
    return Next(row=to(row, "accepted", replace(data(row), invite=new), step=row.step),
                sends=(Send("pair", Event("word:pair_ok_body")),))


def tries(row: Row) -> int:
    return inv(row).attempts + 1


def code_wrong(row: Row, ev: Event, f: object) -> Next:
    new = replace(inv(row), attempts=tries(row))
    return Next(row=to(row, row.state, replace(data(row), invite=new), step=row.step),
                effects=(PairSay(PairWrong(left=CODE_TRIES - tries(row))),))


def wrong_seen(row: Row, ev: Event, f: object) -> Next:
    """Принявший: код у пригласившего не подошёл — сколько попыток осталось."""
    b = ev.body
    assert isinstance(b, PairWrong)
    return Next(row=row, emits=(progress("wrong", inv(row), left=b.left),))


def code_refused(row: Row, ev: Event, f: object) -> Next:
    return closing(row, f, "code", say=said(row, "code"), attempts=tries(row))


def is_try(ok: bool, last: bool | None = None) -> Callable[[Row, Event, object], bool]:
    def guard(row: Row, ev: Event, f: object) -> bool:
        b = ev.body
        if not isinstance(b, CodeTry) or b.ok != ok or fx(f).base.expired or not role_is(row, "inviter"):
            return False
        return last is None or (tries(row) >= CODE_TRIES) == last
    return guard


# ── сессия сопряжения у принявшего ───────────────────────────────────────────
def acceptor_eph(row: Row, ev: Event, f: object) -> Next:
    """`pair_eph` пригласившего: код и ключ сопряжения уже в памяти (примерка вызывающего); шаг — эта сессия."""
    e, x = ev.body, fx(f)
    assert isinstance(e, PairEph)
    new = replace(inv(row), state="connected", peer=e.name, peer_bot=e.bot, peer_version=e.version, peer_line=e.line)
    return Next(row=to(row, "connected", replace(data(row), invite=new), step=x.sid),
                emits=(progress("connected", new, peer=e.name),))


def accept_ok(row: Row, ev: Event, f: object) -> Next:
    """`pair_ok` открылся ключом сопряжения: ответ `pair_admin`, затем ключи линка из конверта — по порядку (линк на
    новые ключи — только после ответа: пригласивший до него живёт на ключах приглашения)."""
    x = fx(f)
    assert x.admin is not None
    return Next(row=to(row, row.state, data(row), step=row.step), effects=(PairSay(x.admin), Host(LinkPeerPut())))


def put_failed(row: Row, ev: Event, f: object) -> bool:
    b = ev.body
    return isinstance(b, LinkDone) and b.op == "peer_put" and not b.ok and role_is(row, "acceptor")


def put_refused(row: Row, ev: Event, f: object) -> Next:
    """Принявший: ключи линка из `pair_ok` не встали либо к шагу уже нет памяти сопряжения (перезапуск между
    `pair_ok` и ключами) — пары у этой стороны не будет: линк на ключах приглашения прочь. Слова второй стороне
    нет, как у любого срыва принявшего: её пара без первой сессии снимется по сроку подтверждения."""
    return closing(row, f, "gone", emits=(progress("refused", inv(row), reason="link"),))


def ok_body(row: Row, ev: Event, f: object) -> Next:
    return Next(row=to(row, row.state, data(row), step=row.step), effects=(Host(LinkRekeyStage()),))


# ── ключи линка и пара ───────────────────────────────────────────────────────
def rekey_staged(row: Row, ev: Event, f: object) -> Next:
    """Ключи к `pair_ok` выпущены: в приглашение — открытый ключ своей стороны (по нему исполнитель узнаёт повтор и
    отдаёт то же тело). Само слово `pair_ok` отдаёт исполнитель шага: в его конверте ключи линка, а итог перехода
    хранится до исполнения и секретов сопряжения не несёт."""
    b, x = ev.body, fx(f)
    assert isinstance(b, LinkDone)
    new = replace(inv(row), rekey=Rekey(pub=b.pub, at=x.now))
    return Next(row=to(row, row.state, replace(data(row), invite=new), step=row.step))


def linked(row: Row, ev: Event, f: object) -> Next:
    """Пара встала (строку пары, ключи и роль вызывающий записал той же транзакцией)."""
    b, x, cur = ev.body, fx(f), inv(row)
    assert isinstance(b, Linked)
    kept = replace(cur, state="accepted", token="", peer_priv="", rekey=None, eph="")
    effects: tuple[Effect, ...] = ()
    if cur.role == "inviter":
        effects = (Host(LinkRekey("commit")), Host(LinkRekey("drop")))
    fields: dict[str, object] = {"peer": b.peer, "invite": cur.id}
    if b.bot:
        fields["bot"] = b.bot
    return Next(row=to(row, "linked", PairData(invite=kept, linked=x.now)), effects=effects,
                emits=(Emit("evt_reservePair_paired", "", fields),))


def unpaired(row: Row, f: object, emit: Emit) -> Next:
    """Пара снята этой транзакцией: стороны зоны (и зона, если в ней гость второй стороны), линк прочь — по порядку.
    Слово `gone` второй стороне говорит вызывающий до перехода (сессией, без ожидания ответа); у снятия по её `gone`
    и у неподтверждённой пары говорить некому. До исхода снятия линка — шаг `gone`; описание линка — из строки пары
    этого снимка: к исполнению действия и к повтору по сроку её уже нет."""
    x = fx(f)
    assert x.base.peer is not None                        # охрана `free` у всех трёх строк удаления
    link = peer_link(x.base.peer)
    effects: list[Effect] = []
    if x.zone:
        effects += [Host(ZoneTeardown()), Host(ZoneWipe())]
    effects += [Host(ZoneLinksDrop()), Host(LinkRollback(link))]
    return Next(row=to(row, "none", PairData(link=link), step=GONE_STEP, f=x, due=True), effects=tuple(effects),
                emits=(emit,))


def peer_name(f: object) -> str:
    peer = fx(f).base.peer
    return peer.name if peer is not None else ""


def unpair_plain(row: Row, ev: Event, f: object) -> Next:
    """Удаление пары кнопкой, терминалом и словом `gone` второй стороны."""
    return unpaired(row, f, Emit("evt_reservePair_unpaired", "", {"peer": peer_name(f)}))


def unpair_unconfirmed(row: Row, ev: Event, f: object) -> Next:
    got = data(row).invite
    return unpaired(row, f, Emit("evt_reservePair_unconfirmed", "",
                                 {"peer": peer_name(f), "invite": got.id if got else ""}))


def free(row: Row, ev: Event, f: object) -> bool:
    x = fx(f).base
    return x.peer is not None and not x.away and not x.hosting


# ── слово `st` и направления ─────────────────────────────────────────────────
def dir_marks(row: Row, f: object) -> tuple[tuple[DirName, ...], tuple[Emit, ...]]:
    """Какие направления выключены версией сейчас и что сказать по смене (по разу на направление)."""
    x = fx(f)
    was = data(row).off
    now: list[DirName] = []
    emits: list[Emit] = []
    pairs: tuple[tuple[DirName, Direction], ...] = (("out", x.base.out), ("inn", x.base.inn))
    for name, d in pairs:
        wire = "out" if name == "out" else "in"
        if not d.ok and d.why in VERSION_WHY:
            now.append(name)
            if name not in was:
                fields: dict[str, object] = {"peer": peer_name(f), "direction": wire, "reason": d.why}
                for k in ("side", "version", "other", "need"):
                    v = getattr(d, k)
                    if v:
                        fields[k] = v
                emits.append(Emit("evt_reservePair_direction_off", "", fields))
        elif name in was:
            emits.append(Emit("evt_reservePair_direction_on", "", {"peer": peer_name(f), "direction": wire}))
    return tuple(now), tuple(emits)


def marks_moved(row: Row, ev: Event, f: object) -> bool:
    return fx(f).base.peer is not None and dir_marks(row, f)[0] != data(row).off


def dir_back(row: Row, f: object) -> bool:
    """Направление, сказанное выключенным, снова готово."""
    now = dir_marks(row, f)[0]
    return any(name not in now for name in data(row).off)


def same_base_new(row: Row, ev: Event, f: object) -> bool:
    st, x = ev.body, fx(f)
    return (isinstance(st, St) and x.base.peer is not None and st.jrn is not None and bool(st.jrn.mine.line)
            and st.jrn.mine.line == x.base_line and not data(row).same_base_told)


def st_seen(row: Row, ev: Event, f: object) -> Next:
    """`st` второй стороны при паре: «одна база» — раз; направления, выключенные версией, — по смене."""
    off, emits = dir_marks(row, f)
    new = replace(data(row), off=off)
    if same_base_new(row, ev, f):
        new = replace(new, same_base=True, same_base_told=True)
        emits = emits + (Emit("evt_reservePair_same_base", "", {"peer": peer_name(f)}),)
    return Next(row=to(row, row.state, new, step=row.step), emits=emits)


__all__ = ["ENDPOINTS_KEPT", "GONE_STEP", "PAIRING", "REFUSAL_WORD", "VERSION_WHY", "WORD_ELSE", "aborted", "accept_ok",
           "acceptor_eph",
           "apart_acceptor", "apart_inviter", "cancelled", "close_again", "closed", "closing", "code_ok",
           "code_refused", "code_wrong", "data", "dir_back", "dir_marks", "expired", "free", "fx", "hello", "hello_ok",
           "hello_refusal", "hello_refused", "inv", "is_try", "issued", "joined", "linked", "marks_moved",
           "newer",
           "ok_body", "peer_name", "progress", "put_failed", "put_refused", "rekey_staged", "role_is", "rollback_done",
           "said", "same_base_new", "st_seen", "to", "tries", "unpair_plain", "unpair_unconfirmed", "unpaired",
           "wrong_seen"]
