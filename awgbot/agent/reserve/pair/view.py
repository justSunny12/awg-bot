"""view.py — чтения подпакета пары: идущее приглашение ресурсом экрана, идёт ли сопряжение, роль в линке и чем сеанс
ведёт сессию сопряжения. Ничего не пишут."""
from __future__ import annotations

import logging

from awgbot.agent.reserve.fsm.table import Row
from awgbot.agent.reserve.model import CHANNEL_PORT
from awgbot.agent.reserve.pair._ctx import Ctx, b64
from awgbot.agent.reserve.pair.linkof import invite_net
from awgbot.agent.reserve.pair.model import PairingLink
from awgbot.agent.reserve.pair.store.model import Role
from awgbot.agent.reserve.res.model import Invite
from awgbot.agent.wire import keys as wkeys
from awgbot.agent.wire.pair import invite as awgp
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.reserve")


class View:
    def __init__(self, c: Ctx) -> None:
        self._c = c

    def resource(self, row: Row | None = None) -> Invite | None:
        """Идущее приглашение или подключение — без секретов; нет — `None`. `code_ready`: у пригласившего — можно
        вводить код (сессия подключилась, код в памяти), у принявшего — код показан."""
        c = self._c
        r = c.row() if row is None else row
        inv = c.invitation(r)
        if inv is None:
            return None
        live = c.memory.of(inv.id)
        has_code = live is not None and bool(live.code)
        ready = has_code and (inv.role == "acceptor" or r.state == "connected")
        return Invite(id=inv.id, role=inv.role, state=inv.state, expires=inv.expires, endpoints=tuple(inv.endpoints),
                      sessions=inv.sessions, code_ready=ready, refused_peer=inv.refused_peer,
                      refused_version=inv.refused_version)

    def live(self) -> bool:
        return self._c.row().state in ("waiting", "connected", "accepted")

    def role(self) -> Role | None:
        c = self._c
        inv = c.invitation()
        if inv is not None:
            return inv.role
        peer = c.store.peer()
        return peer.role if peer is not None else None

    def pairing_link(self) -> PairingLink | None:
        c = self._c
        if c.store.peer() is not None:
            return None
        row = c.row()
        inv = c.invitation(row)
        if inv is None or row.state == "closing":
            # закрывающееся приглашение новых сессий не ведёт: слово отказа уходит по уже открытой, ключ сессии
            # сопряжения сеансу больше не нужен
            return None
        port = Port(int(c.settings.get(CHANNEL_PORT)))
        if inv.role == "acceptor":
            live = c.memory.of(inv.id)
            j = live.joining if live is not None else None
            return None if j is None else PairingLink(addr=j.addr, port=port, key=j.key, hello=j.hello)
        try:
            addr = invite_net(inv.token)[1]
            key = wkeys.pair_key(b64(bytes.fromhex(inv.peer_priv)))
        except (awgp.InviteError, ValueError) as e:
            log.warning("резерв: сессия сопряжения не собрана — запись приглашения не по форме (%s)", type(e).__name__)
            return None
        return PairingLink(addr=addr, port=port, key=key, hello=None)


__all__ = ["View"]
