"""Вторая сторона на проводе для тестов подпакета пары и ходы сопряжения целиком (одна сторона — `Pairing` стенда,
вторая — эта, со своей парой X25519 и `wire/sas` доменом пары). Догадки — в шапке `_make.py` (п. 5, 6)."""
from __future__ import annotations

import base64
from dataclasses import replace
from typing import Any

from awgbot.agent.wire import sas
from awgbot.agent.wire.pair import invite as winvite
from awgbot.agent.wire.pair import pairing as wpairing
from awgbot.agent.wire.pair import words
from awgbot.agent.wire.pair.st import St, StPkg
from awgbot.proto.release import LINE, VERSION
from tests5.kit import FakeClock

from ._make import (ACCEPTOR4, BOX_OBF, INV_PEER_PRIV, INV_SELF_PUB, NEW_PEER_PRIV, NEW_PSK, NEW_SELF_PUB, OTHER_LINE,
                    PEER_DESC, PEER_HOST, PEER_LINK_PORT, SID, TOKEN_OBF, Rig)


# ── вторая сторона на проводе (своя пара X25519, `wire/sas` доменом пары) ────
class TestAcceptor:
    """Принявший приглашение — вторая сторона стенда, у которого `Pairing` — пригласивший."""
    __test__ = False

    def __init__(self, *, name: str = "Beta", gw: bool = True, line: str = LINE, version: str = VERSION,
                 gen: int = 2) -> None:
        self.priv, self.pub = sas.new_pair()
        self.name, self.gw, self.line, self.version, self.gen = name, gw, line, version, gen
        self.code = ""
        self.kp = b""
        self.k = b""
        self.pair_id = ""

    def hello(self, pair_id: str, **over: Any) -> words.PairHello:
        self.pair_id = pair_id
        base = words.PairHello(pair=pair_id, eph=self.pub.hex(), name=self.name, version=self.version, line=self.line,
                               gen=self.gen, ports=(51830,), bot="beta_bot", gw=self.gw)
        return replace(base, **over)

    def eph_in(self, word: words.PairEph) -> str:
        theirs = bytes.fromhex(word.eph)
        self.k = sas.shared(self.priv, theirs)
        self.code = sas.code(self.pair_id, None, self.pub, theirs, self.k, tag=sas.PAIR_SAS_TAG)
        self.kp = sas.pair_key(self.pair_id, self.k, tag=sas.PAIR_KEY_TAG)
        return self.code

    def open_ok(self, word: words.PairOk) -> wpairing.PairOkBox:
        return wpairing.parse_pair_ok(sas.unseal(self.kp, word.sealed))

    def admin_word(self, admin: tuple[dict[str, str], ...] = PEER_DESC, *, kp: bytes | None = None,
                   host: str = PEER_HOST) -> words.PairAdmin:
        box = wpairing.PairAdminBox(admin=tuple(dict(e) for e in admin), self_host=host)
        return words.PairAdmin(sealed=sas.seal(self.kp if kp is None else kp, wpairing.pack_pair_admin(box)))


class TestInviter:
    """Пригласивший — вторая сторона стенда, у которого `Pairing` — принявший: строка приглашения и его половина
    сопряжения."""
    __test__ = False

    def __init__(self, clock: FakeClock, *, pair_id: str = "a1b2c3d4e5f60718", version: str = VERSION,
                 line: str = LINE, expires_in: int = 3600, gen: int = 2, name: str = "Beta") -> None:
        self.pair_id, self.version, self.line, self.gen, self.name = pair_id, version, line, gen, name
        self.expires = int(clock.now().timestamp()) + expires_in
        self.priv, self.pub = sas.new_pair()
        self.code = ""
        self.kp = b""

    def token(self, **over: Any) -> str:
        fields: dict[str, Any] = dict(version=self.version, line=self.line, pair_id=self.pair_id, expires=self.expires,
                                      host=PEER_HOST, pair_port=PEER_LINK_PORT, peer_addr=ACCEPTOR4,
                                      inviter_pub=base64.b64decode(INV_SELF_PUB),
                                      peer_priv=base64.b64decode(INV_PEER_PRIV), obf=TOKEN_OBF, awg_gen=self.gen)
        fields.update(over)
        return winvite.encode(winvite.Invite(**fields))

    def hello_in(self, hello: words.PairHello) -> str:
        theirs = bytes.fromhex(hello.eph)
        k = sas.shared(self.priv, theirs)
        self.code = sas.code(self.pair_id, None, theirs, self.pub, k, tag=sas.PAIR_SAS_TAG)
        self.kp = sas.pair_key(self.pair_id, k, tag=sas.PAIR_KEY_TAG)
        return self.code

    def eph_word(self, **over: Any) -> words.PairEph:
        base = words.PairEph(eph=self.pub.hex(), name=self.name, version=self.version, line=self.line, gen=self.gen,
                             ports=(51830,), bot="beta_bot", gw=True)
        return replace(base, **over)

    def ok_box(self, *, line: str = OTHER_LINE, admin: tuple[dict[str, str], ...] = PEER_DESC) -> wpairing.PairOkBox:
        return wpairing.PairOkBox(psk=NEW_PSK, priv=NEW_PEER_PRIV, peer_pub=NEW_SELF_PUB, obf=BOX_OBF,
                                  admin=tuple(dict(e) for e in admin), self_host=PEER_HOST, line=line)

    def ok_word(self, *, kp: bytes | None = None, raw: dict[str, Any] | None = None, **box: Any) -> words.PairOk:
        body = raw if raw is not None else wpairing.pack_pair_ok(self.ok_box(**box))
        return words.PairOk(sealed=sas.seal(self.kp if kp is None else kp, body))


def peer_st(**kw: Any) -> St:
    """`st` второй стороны при паре."""
    base = St(ready=True, name="Beta", version=VERSION, gen=2, ports=(51830,), host=PEER_HOST, you="",
              admin=PEER_DESC, admin_opened=False, gw=True, tg_path=False, out="home", inn="idle", ep="",
              pkg=StPkg(gen=0, fp=""), healthy=True, can_return=True, online=0, mem_free=0)
    return replace(base, **kw)



# ── ходы сопряжения целиком (одна сторона — `Pairing`, вторая — стенд на проводе) ──
def to_connected(rig: Rig, acc: TestAcceptor | None = None) -> tuple[Any, TestAcceptor]:
    """Пригласивший: приглашение выпущено, принявший подключился (`pair_hello`), разовые ключи обменены."""
    acc = acc or TestAcceptor()
    invited = rig.pairing.issue()
    rig.pairing.word_in(acc.hello(invited.invite.id), sid=SID)
    rig.drain()
    ephs = rig.said_of(words.PairEph)
    assert ephs, "пригласивший не ответил разовым ключом на pair_hello"
    acc.eph_in(ephs[-1])
    return invited, acc


def to_accepted(rig: Rig, acc: TestAcceptor | None = None) -> tuple[Any, TestAcceptor, wpairing.PairOkBox]:
    """Пригласивший: верный код введён, тело `pair_ok` сказано и открыто ключом сопряжения второй стороны."""
    invited, acc = to_connected(rig, acc)
    got = rig.pairing.code_in(acc.code)
    assert got.result == "ok", f"верный код не принят: {got.result}"
    oks = rig.ask_pair_ok()
    assert oks, "после верного кода тела pair_ok нет"
    return invited, acc, acc.open_ok(oks[-1])


def link_inviter(rig: Rig, acc: TestAcceptor | None = None,
                 admin: tuple[dict[str, str], ...] = PEER_DESC) -> tuple[Any, TestAcceptor]:
    """Пригласивший: пара встала (принявший отдал `pair_admin`)."""
    invited, acc, _box = to_accepted(rig, acc)
    rig.pairing.word_in(acc.admin_word(admin), sid=SID)
    rig.drain()
    return invited, acc


def to_acceptor_connected(rig: Rig, inv: TestInviter | None = None, *, rf: bool = True) -> TestInviter:
    """Принявший: подключился по строке, получил разовый ключ пригласившего."""
    inv = inv or TestInviter(rig.clock)
    rig.pairing.accept_go(inv.token(), rf)
    link = rig.pairing.pairing_link()
    assert link is not None and link.hello is not None, "после «Подключиться» нет pair_hello принявшего"
    inv.hello_in(link.hello)
    rig.pairing.word_in(inv.eph_word(), sid=SID)
    rig.drain()
    return inv


def link_acceptor(rig: Rig, inv: TestInviter | None = None, **box: Any) -> TestInviter:
    """Принявший: пара встала (пригласивший отдал `pair_ok`, принявший — `pair_admin`)."""
    inv = to_acceptor_connected(rig, inv)
    rig.pairing.word_in(inv.ok_word(**box), sid=SID)
    rig.drain()
    return inv


__all__ = ["TestAcceptor", "TestInviter", "link_acceptor", "link_inviter", "peer_st", "to_acceptor_connected",
           "to_accepted", "to_connected"]
