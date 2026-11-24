"""inbound.py — слова канала пары подпакету: слова сессии сопряжения (на сессию `sid`), `st` и `gone` обычной сессии.

Каждое слово — событием автомату `pair`. Что выводится из разовых ключей (код, ключ сопряжения), считается до перехода
«примеркой» памяти и ложится в память, только если переход случился. Конверт `pair_ok` / `pair_admin`, не открывшийся
ключом сопряжения или не по форме, — отказ `WordRefused`: ничего не пишется, память сопряжения прежняя, приглашение
живо (сеанс по отказу рвёт сессию сопряжения); в отказе и строке журнала — только вид слова и класс ошибки.
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import replace
from typing import Callable, TypeVar

from awgbot.agent.reserve.pair._ctx import Ctx, sent
from awgbot.agent.reserve.pair.admin import PeerAdminImpl
from awgbot.agent.reserve.pair.api import WordRefused
from awgbot.agent.reserve.pair.linkof import invite_net
from awgbot.agent.reserve.pair.memory import Live, acceptor_session, inviter_session
from awgbot.agent.reserve.pair.model import Abort, Cancel, Linked
from awgbot.agent.reserve.pair.store.model import Invitation, PeerPut
from awgbot.agent.wire import sas
from awgbot.agent.wire.pair.pairing import PairFormError, parse_pair_admin, parse_pair_ok
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.pair.words import Gone, PairAdmin, PairEph, PairHello, PairOk, PairWrong
from awgbot.agent.wire.pair.words import PairRefused as RefusedWord
from awgbot.proto.release import LINE

log = logging.getLogger("awgbot.agent.reserve")

Word = PairHello | PairEph | PairWrong | RefusedWord | PairOk | PairAdmin | Gone | St
PAIRING = ("waiting", "connected", "accepted")
B = TypeVar("B")


def opened(parse: Callable[[object], B], kp: bytes, sealed: str, kind: str) -> B:
    """Конверт слова сопряжения — открытым и разобранным; не открылся ключом сопряжения или не по форме —
    `WordRefused`. Отказ поднимается вне разбора ошибки: цепочки причин у него нет, значениям конверта и ключа в
    нём взяться неоткуда; в журнал — вид слова и класс ошибки."""
    try:
        return parse(sas.unseal(kp, sealed))
    except (sas.SealError, PairFormError) as e:
        fault = type(e).__name__
    log.warning("резерв: конверт %s не принят (%s) — приглашение живо", kind, fault)
    raise WordRefused(kind)


class Inbound:
    def __init__(self, c: Ctx, admin: PeerAdminImpl, peer_gone: Callable[[], None]) -> None:
        self._c = c
        self._admin = admin
        self._peer_gone = peer_gone

    def word_in(self, word: Word, *, sid: str) -> None:
        if isinstance(word, St):
            self._st(word)
            self._admin.st_in(word)
            return
        if isinstance(word, Gone):
            self._peer_gone()
            return
        c = self._c
        row = c.row()
        inv = c.invitation(row)
        if inv is None:
            log.info("резерв: слово сопряжения «%s» без идущего приглашения — не принято", getattr(word, "KIND", "?"))
            return
        try:
            if isinstance(word, PairHello):
                self._hello(row.state, inv, word, sid)
            elif isinstance(word, PairEph):
                self._eph(inv, word, sid)
            elif isinstance(word, PairWrong):
                c.send("word:accept_wrong", word)
            elif isinstance(word, RefusedWord):
                self._refused(inv, word)
            elif isinstance(word, PairOk):
                self._ok(inv, word, sid)
            elif isinstance(word, PairAdmin):
                self._admin_word(row.state, inv, word, sid)
        finally:
            c.settle()

    # ── пригласивший ─────────────────────────────────────────────────────────
    def _hello(self, state: str, inv: Invitation, word: PairHello, sid: str) -> None:
        c = self._c
        if inv.role != "inviter":
            return
        # адрес подключившегося — до перехода и вне транзакции; не узнан — пусто (и прежний адрес сессии не держим)
        base = replace(c.memory.of(inv.id) or Live(id=inv.id, role="inviter"), addr=c.peer_addr())
        cand = base
        try:
            eph = bytes.fromhex(word.eph)
            if len(eph) == 32:
                cand = inviter_session(base, sid, eph)
        except ValueError:
            pass
        with c.memory.trying(cand):
            rid = c.send("word:pair_hello", word)
        if rid in ("pair.T17", "pair.T18"):
            c.memory.put(cand)
            log.info("резерв: сопряжение — сессия %s", sid)
        elif not rid and state in PAIRING and word.pair == inv.id and not word.gw and not c.reader.gw():
            # правила на такой `pair_hello` в таблице нет: пара без единого шлюза не нужна никому — закрываем сами
            c.in_tx(lambda cur: sent(c.send("button:invite_cancel", Cancel(id=inv.id, why="nogw"), cur)))
            log.warning("резерв: сопряжение — «%s» на %s не принят: шлюза своей линии нет ни у одной стороны, "
                        "приглашение закрыто", word.name, word.version)
        elif not rid:
            log.info("резерв: сопряжение — pair_hello «%s» не к месту: не принят", word.name)

    def _admin_word(self, state: str, inv: Invitation, word: PairAdmin, sid: str) -> None:
        c = self._c
        live = c.memory.of(inv.id)
        if inv.role != "inviter" or state != "accepted" or live is None or live.sid != sid or not live.kp:
            log.info("резерв: сопряжение — pair_admin не к месту: не принят")
            return
        box = opened(parse_pair_admin, live.kp, word.sealed, "pair_admin")
        try:
            cidr, _addr, _port = invite_net(inv.token)
        except ValueError as e:
            log.warning("резерв: сопряжение — запись приглашения не по форме (%s): пара не записана",
                        type(e).__name__)
            return
        # второй сервер своего адреса не назвал — запасным идёт адрес, с которого он подключился
        linked = Linked(peer=inv.peer, host=box.self_host or live.addr, bot=inv.peer_bot, version=inv.peer_version,
                        line=inv.peer_line, peer_port=int(c.own_port()))
        if not c.link_pair(role="inviter", kind="word:pair_admin", linked=linked, descriptor=list(box.admin),
                           cidr=cidr):
            log.warning("резерв: сопряжение — пара не записана (переход не лёг)")

    def _refused(self, inv: Invitation, word: RefusedWord) -> None:
        c = self._c
        if inv.role == "inviter":
            body: object = Cancel(id=inv.id, why=word.code)
            kind = "button:invite_cancel"
        else:
            body, kind = Abort(why="refused", code=word.code), "word:accept_abort"
        c.in_tx(lambda cur: sent(c.send(kind, body, cur)))
        log.warning("резерв: сопряжение — вторая сторона отказала (%s)", word.code)

    # ── принявший ────────────────────────────────────────────────────────────
    def _eph(self, inv: Invitation, word: PairEph, sid: str) -> None:
        c = self._c
        live = c.memory.of(inv.id)
        if inv.role != "acceptor" or live is None or live.joining is None:
            return
        if word.line != LINE:
            c.in_tx(lambda cur: sent(c.send("word:accept_abort", Abort(why="release"), cur)))
            return
        try:
            cand = acceptor_session(live, sid, bytes.fromhex(word.eph))
        except ValueError:
            log.warning("резерв: сопряжение — разовый ключ пригласившего не по форме")
            return
        with c.memory.trying(cand):
            rid = c.send("word:accept_eph", word)
        if rid == "pair.T11":
            c.memory.put(cand)

    def _ok(self, inv: Invitation, word: PairOk, sid: str) -> None:
        c = self._c
        live = c.memory.of(inv.id)
        if inv.role != "acceptor" or live is None or live.sid != sid or not live.kp:
            return
        box = opened(parse_pair_ok, live.kp, word.sealed, "pair_ok")
        mine = c.reader.line()
        if box.line and mine and box.line == mine:
            # база поднята из копии второго сервера: журнал различает стороны по линии базы — пары не будет
            log.error("резерв: сопряжение отклонено — линия базы у обоих серверов одна")
            c.in_tx(lambda cur: sent(c.send("word:accept_abort", Abort(why="same_base"), cur)))
            return
        cand = replace(live, accept=box)
        with c.memory.trying(cand):
            rid = c.send("word:accept_ok")                # без тела: конверту в журнале переходов делать нечего
        if rid == "pair.T13":
            c.memory.put(cand)

    # ── обычная сессия ───────────────────────────────────────────────────────
    def _st(self, st: St) -> None:
        c = self._c

        def step(cur: sqlite3.Cursor) -> str:
            c.store.peer_put(cur, PeerPut(name=st.name or None, host=st.host or None))
            c.keys.exposed_in(st.exposed)
            return sent(c.send("word:st", st, cur))
        c.in_tx(step)


__all__ = ["Inbound", "Word", "opened"]
