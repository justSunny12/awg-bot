"""_facts.py — стенд стороны ключей резерва (`cand_keys.PeerKeysSide`); стенд читателя фактов — `_reader.py`.

Сторона ключей (`keys_rig`): настоящие ядро и состояние `st_reserve` (стенд `pair_keys`), строка пары и сессия —
`fake(Протокол)`; `rig.state` считает записи и по слову теста отказывает на `put`. Сервер стенда — принявший (линия
`b`): линия второй стороны — `a`.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast, get_args

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.package.model import PkgIn
from awgbot.agent.reserve.pair.keys.crypto import BOX_LEN
from awgbot.agent.reserve.pair.keys.model import M_LEN, RESERVE_X
from awgbot.agent.reserve.pair.store.model import Peer, Role
from awgbot.agent.reserve.quorum import cand_krec
from awgbot.agent.reserve.quorum.cand_keys import PeerKeysSide
from awgbot.agent.reserve.quorum.cand_model import PeerKeys, PeerKeysState
from awgbot.agent.reserve.quorum.cand_needs import PeerKeysRead
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.wire.quorum.words import QKeys, QKeysOk
from awgbot.proto.types import Moment
from tests5.kit import FakeClock, fake
from tests5.reserve.pair_keys import _make as keys_make
from tests5.reserve.qkeys._make import Flaky

LOGGER = "awgbot.agent.reserve"
KEY = cand_krec.KEY
INVITER = "inviter"
ACCEPTER = next(str(r) for r in get_args(Role) if r != INVITER)

# заглушки нужной длины и формы: точки и ящики
CY = (b"\xa1" * M_LEN).hex()
CBOX = (b"\xb2" * BOX_LEN).hex()
Y = (b"\xc3" * M_LEN).hex()
QBOX = (b"\xd4" * BOX_LEN).hex()
SECRETS = (CY, CBOX, Y, QBOX)
MF = "dummymf1"


def qf(n: int) -> str:
    return f"dummyqf{n}"


def word(*, poly: int = 0, **kw: Any) -> QKeys:
    """Слово `qkeys` линии `a`; `poly` — номер многочлена (0 — части многочлена в слове нет)."""
    w = QKeys(l="a", m_gen=1, x=RESERVE_X, c_gen=1, cy=CY, cbox=CBOX, mf=MF)
    if poly:
        w = replace(w, q_gen=poly, thr=2, y=Y, qbox=QBOX, qf=qf(poly))
    return replace(w, **kw)


def keys(at: Moment, *, poly: int = 0, **kw: Any) -> PeerKeys:
    """Поколение записи, каким его кладёт слово `word(...)` с теми же полями."""
    k = PeerKeys(l="a", m_gen=1, mf=MF, c_gen=1, cy=CY, cbox=CBOX, at=at)
    if poly:
        k = replace(k, q_gen=poly, thr=2, y=Y, qbox=QBOX, qf=qf(poly))
    return replace(k, **kw)


def pkg(m_gen: int = 1, mf: str = MF) -> PkgIn:
    return PkgIn(gen=1, fp="dummyfp", size=cast(Any, 10), at=Moment(FakeClock().moment()), m_gen=m_gen, mf=mf,
                 has_dns=False, db_size=cast(Any, 0))


@dataclass
class KeysRig:
    kernel: Kernel
    clock: FakeClock
    state: Flaky
    store: Any
    session: Any
    side: PeerKeysSide

    def pair(self, role: str = ACCEPTER) -> None:
        row: dict[str, Any] = dict(name="Beta", host="198.51.100.7", link=keys_make.LINK, cidr="192.0.2.0/30",
                                   pair_port=51820, peer_port=51821, role=role, bot="beta_bot",
                                   created=self.clock.moment())
        self.store.reset("peer").answer("peer", Peer(**row))

    def unpair(self) -> None:
        self.store.reset("peer").answer("peer", None)

    def restart(self) -> PeerKeysSide:
        """Процесс перезапущен: новая сторона над той же базой и теми же соседями."""
        self.side = PeerKeysSide(self.kernel, cast(Any, self.state), self.session, self.store, self.clock.clock)
        return self.side

    def now(self) -> Moment:
        return Moment(self.clock.moment())

    def raw(self) -> str | None:
        return self.state.get(KEY)

    def rec(self) -> PeerKeysState | None:
        return cand_krec.load(self.raw())

    def put(self, cur: PeerKeys, prev: PeerKeys | None = None) -> None:
        self.state.inner.put(KEY, cand_krec.dump(PeerKeysState(cur=cur, prev=prev)))

    def acks(self) -> list[QKeysOk]:
        return [c["word"] for c in self.session.calls_of("say")]


def keys_rig(tmp_path: Path, *, role: str = ACCEPTER, paired: bool = True, name: str = "qkeys_in.db") -> KeysRig:
    base = keys_make.make(tmp_path, name=name)
    session = fake(Session)
    session.answer("say", True)
    rig = KeysRig(kernel=base.kernel, clock=base.clock, state=Flaky(base.state), store=base.store, session=session,
                  side=cast(Any, None))
    if paired:
        rig.pair(role)
    else:
        rig.unpair()
    rig.restart()
    reads: PeerKeysRead = rig.side                       # сторона подходит под шов читателя фактов
    assert reads is rig.side
    return rig


__all__ = ["ACCEPTER", "CBOX", "CY", "INVITER", "KEY", "KeysRig", "LOGGER", "MF", "QBOX", "SECRETS", "Y", "keys",
           "keys_rig", "pkg", "qf", "word"]
