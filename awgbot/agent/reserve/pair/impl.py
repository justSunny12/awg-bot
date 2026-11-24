"""impl.py — исполнение `Pairing`: один объект над частями подпакета (действия пригласившего и принявшего, слова,
снятие пары и такт, исполнитель действий линка, чтения). Своей логики здесь нет — только раздача по частям."""
from __future__ import annotations

from awgbot.agent.reserve.acts.model import AcceptInfo, Invited, PairCode
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.model import PeerName
from awgbot.agent.reserve.pair.accept_acts import AcceptActs
from awgbot.agent.reserve.pair.drop import Drop
from awgbot.agent.reserve.pair.inbound import Inbound, Word
from awgbot.agent.reserve.pair.invite_acts import InviteActs
from awgbot.agent.reserve.pair.linkacts import LinkActs
from awgbot.agent.reserve.pair.model import LinkAct, PairingLink, UnpairBy
from awgbot.agent.reserve.pair.store.model import Role
from awgbot.agent.reserve.pair.view import View
from awgbot.agent.reserve.res.model import Invite


class PairingImpl:
    def __init__(self, view: View, invites: InviteActs, accepts: AcceptActs, inbound: Inbound, drop: Drop,
                 links: LinkActs) -> None:
        self._view, self._invites, self._accepts = view, invites, accepts
        self._inbound, self._drop, self._links = inbound, drop, links

    # ── действия раздела ─────────────────────────────────────────────────────
    def issue(self) -> Invited:
        return self._invites.issue()

    def accept_check(self, token: str) -> AcceptInfo:
        return self._accepts.accept_check(token)

    def accept_go(self, token: str, rf_via_mine: bool) -> Invite:
        return self._accepts.accept_go(token, rf_via_mine)

    def code_in(self, text: str) -> PairCode:
        return self._invites.code_in(text)

    def cancel(self, id: str = "") -> Invite:
        return self._invites.cancel(id)

    def unpair(self, by: UnpairBy = "button") -> PeerName:
        return self._drop.unpair(by)

    # ── слова и такт ─────────────────────────────────────────────────────────
    def word_in(self, word: Word, *, sid: str) -> None:
        self._inbound.word_in(word, sid=sid)

    def tick(self) -> None:
        self._drop.tick()

    def execute(self, op: LinkAct, key: str) -> Event:
        return self._links.execute(op, key)

    # ── чтения ───────────────────────────────────────────────────────────────
    def invite(self) -> Invite | None:
        return self._view.resource()

    def live(self) -> bool:
        return self._view.live()

    def role(self) -> Role | None:
        return self._view.role()

    def pairing_link(self) -> PairingLink | None:
        return self._view.pairing_link()


__all__ = ["PairingImpl"]
