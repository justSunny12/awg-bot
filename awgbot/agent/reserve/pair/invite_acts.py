"""invite_acts.py — действия пригласившего: «📤 Пригласить» (`issue`), «⬅️ Отменить» (`cancel`, обе роли), код
сопряжения из чата (`code_in`).

Линк приглашения ставится до перехода (служба хоста — вне транзакции); переход не случился — линк снимается. Таблица
файервола после приглашения пересобирается строго: отказ — приглашение закрывается и отказ уходит вызывающему.
"""
from __future__ import annotations

import logging
import secrets

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.acts.model import Invited, PairCode
from awgbot.agent.reserve.model import PAIR_CIDR, READY
from awgbot.agent.reserve.pair._ctx import Ctx, key_bytes, sent
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.agent.reserve.pair.facts import tg_ready
from awgbot.agent.reserve.pair.linkof import LINK_IF
from awgbot.agent.reserve.pair.memory import Live
from awgbot.agent.reserve.pair.model import CODE_TRIES, INVITE_S, Cancel, CodeTry, PairRefused, Staged
from awgbot.agent.reserve.pair.moves import GONE_STEP
from awgbot.agent.reserve.pair.view import View
from awgbot.agent.reserve.res.model import Invite
from awgbot.agent.wire import sas
from awgbot.agent.wire import token as tw
from awgbot.agent.wire.pair import invite as awgp
from awgbot.agent.wire.pair.words import pair_hosts
from awgbot.core.link.model import Obf, PairLink
from awgbot.proto.release import LINE, VERSION
from awgbot.proto.types import Net4

log = logging.getLogger("awgbot.agent.reserve")


def token_obf(obf: Obf) -> tw.Obf:
    """Обфускация линка из ответа службы хоста — в форму строки приглашения (H — парой границ)."""
    def pair(v: str) -> tuple[int, int]:
        lo, _, hi = str(v).partition("-")
        return int(lo), int(hi or lo)
    h1, h2, h3, h4 = (pair(obf.h1), pair(obf.h2), pair(obf.h3), pair(obf.h4))
    return tw.Obf(jc=int(obf.jc), jmin=int(obf.jmin), jmax=int(obf.jmax),
                  s=(int(obf.s1), int(obf.s2), int(obf.s3), int(obf.s4)), h=(h1, h2, h3, h4))


class InviteActs:
    def __init__(self, c: Ctx, view: View) -> None:
        self._c = c
        self._view = view

    # ── «📤 Пригласить» ──────────────────────────────────────────────────────
    def issue(self) -> Invited:
        c = self._c
        row = c.row()
        peer = c.store.peer()
        if peer is not None or row.step.startswith(GONE_STEP):
            raise PairRefused("paired", peer=peer.name if peer is not None else "")
        host = str(c.configs.own_host() or "")
        if not host:
            raise PairRefused("no_host")
        if not c.settings.get(READY):
            raise PairRefused("not_ready")
        if not tg_ready(c.identity, c.telegram):
            raise PairRefused("no_telegram")
        old = c.invitation(row)
        stale = old.id if old is not None else ""
        if old is not None:
            was = c.link_now()
            if was is not None:
                self._rollback(was, "replaced")
            else:
                log.warning("резерв: линк прежнего приглашения не описан — не снят")
        pid = secrets.token_hex(8)
        cidr = Net4(str(c.settings.get(PAIR_CIDR)))
        link = PairLink(iface=LINK_IF, net=cidr, port=c.own_port(), pair_id=pid)
        try:
            staged = c.host.stage(link)
        except LinkRefused as e:
            self._rollback(link, "stage")
            raise PairRefused("link", step="stage", code=e.code) from None
        except HostRefused:
            self._rollback(link, "stage")               # конфиг со штампом мог лечь до отказа — линк-сирота
            raise
        keys = staged.keys
        if staged.ran.end != "ok" or keys is None:
            self._rollback(link, "stage")
            raise PairRefused("link", step="stage", code=str(staged.ran.why or staged.ran.end))
        expires = c.clock.after(INVITE_S)
        try:
            token = awgp.encode(awgp.Invite(
                version=VERSION, line=LINE, pair_id=pid, expires=int(c.clock.parse(expires).timestamp()), host=host,
                pair_port=int(link.port), peer_addr=pair_hosts(cidr)[0],
                inviter_pub=key_bytes(keys.self_pub), peer_priv=key_bytes(keys.peer_priv), obf=token_obf(keys.obf),
                awg_gen=int(c.compat.mine(None).gen)))
        except (awgp.InviteError, ValueError) as e:
            self._rollback(link, "token")
            raise PairRefused("link", step="stage", code="token") from e
        body = Staged(id=pid, expires=expires, token=token, peer_priv=key_bytes(keys.peer_priv).hex())
        rid = c.in_tx(lambda cur: sent(c.send("button:invite_issue", body, cur)))
        if not rid:
            self._rollback(link, "race")
            peer = c.store.peer()
            raise PairRefused("paired", peer=peer.name if peer is not None else "")
        c.memory.put(None)
        c.settle()
        try:
            c.firewall.sync()                             # карантин линка пары — сразу
        except Exception:
            self._close("cancel")
            raise
        log.info("резерв: приглашение выпущено (номер %s…)", pid[:4])
        got = self._view.resource()
        assert got is not None
        return Invited(invite=got, token=token, stale=stale)

    def _rollback(self, link: PairLink, why: str) -> None:
        try:
            self._c.host.rollback(link)
        except (LinkRefused, HostRefused) as e:
            log.warning("резерв: линк пары не снят (%s): %s", why, getattr(e, "code", e))

    def _close(self, why: str) -> None:
        c = self._c
        inv = c.invitation()
        if inv is not None:
            c.in_tx(lambda cur: sent(c.send("button:invite_cancel", Cancel(id=inv.id, why="cancel"), cur)))
        log.warning("резерв: приглашение закрыто (%s)", why)

    # ── «⬅️ Отменить» ────────────────────────────────────────────────────────
    def cancel(self, id: str = "") -> Invite:
        c = self._c
        row = c.row()
        inv = c.data(row).invite
        if inv is None or row.state not in ("waiting", "connected", "accepted"):
            raise PairRefused("gone")
        if id and id != inv.id:
            raise PairRefused("foreign")
        rid = c.in_tx(lambda cur: sent(c.send("button:invite_cancel", Cancel(id=id, why="cancel"), cur)))
        if not rid:
            raise PairRefused("gone")
        c.settle()
        got = self._view.resource()
        return got if got is not None else Invite(id=inv.id, role=inv.role, state="closing", expires=inv.expires,
                                                  endpoints=tuple(inv.endpoints), sessions=inv.sessions,
                                                  code_ready=False, refused_peer=inv.refused_peer,
                                                  refused_version=inv.refused_version)

    # ── код сопряжения ───────────────────────────────────────────────────────
    def code_in(self, text: str) -> PairCode:
        c = self._c
        code = sas.normalize(text)
        if code is None:
            return PairCode(result="format", left=0, invite=self._view.resource())
        row = c.row()
        inv = c.data(row).invite
        if inv is None or inv.role != "inviter" or row.state not in ("waiting", "connected"):
            return PairCode(result="gone", left=0, invite=self._view.resource())
        before = self._view.resource()                   # закрытое приглашение ответ несёт таким, каким оно было
        if c.clock.passed(str(inv.expires)):
            c.in_tx(lambda cur: sent(c.send("button:pair_code", CodeTry(ok=False), cur)))
            c.settle()
            return PairCode(result="expired", left=0, invite=before)
        live: Live | None = c.memory.of(inv.id)
        if live is None or not live.code or row.state != "connected":
            return PairCode(result="wait", left=0, invite=self._view.resource())
        ok = sas.same(code, live.code)
        rid = c.in_tx(lambda cur: sent(c.send("button:pair_code", CodeTry(ok=ok), cur)))
        c.settle()
        res = self._view.resource()
        if rid == "pair.T21":
            log.info("резерв: сопряжение — код верный")
            return PairCode(result="ok", left=0, invite=res)
        if rid == "pair.T22":
            now = c.data(c.row()).invite
            left = 0 if now is None else max(0, CODE_TRIES - now.attempts)
            return PairCode(result="wrong", left=left, invite=res)
        if rid == "pair.T23":
            return PairCode(result="refused", left=0, invite=before)
        if rid == "pair.T24":
            return PairCode(result="expired", left=0, invite=before)
        return PairCode(result="gone", left=0, invite=res)


__all__ = ["InviteActs", "token_obf"]
