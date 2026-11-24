"""accept_acts.py — действия принявшего: проверка строки приглашения (`accept_check`, ничего не пишет) и «🛟
Подключиться» (`accept_go`): линк принявшего на ключах приглашения, разовая пара X25519 и `pair_hello` — в память
процесса, переход `button:accept_go`; сессию сопряжения ведёт сеанс по `pairing_link()`."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.reserve.acts.model import AcceptInfo, AcceptWarn
from awgbot.agent.reserve.model import READY, RF_VIA_MINE
from awgbot.agent.reserve.pair._ctx import Ctx, b64, sent
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.agent.reserve.pair.facts import Reader, tg_ready
from awgbot.agent.reserve.pair.linkof import LINK_IF, net30
from awgbot.agent.reserve.pair.memory import Joining, Live
from awgbot.agent.reserve.pair.model import Cancel, Joined, PairRefused
from awgbot.agent.reserve.pair.moves import GONE_STEP
from awgbot.agent.reserve.pair.view import View
from awgbot.agent.reserve.res.model import Invite
from awgbot.agent.wire import keys as wkeys
from awgbot.agent.wire import sas
from awgbot.agent.wire import token as tw
from awgbot.agent.wire.pair import invite as awgp
from awgbot.agent.wire.pair.words import PairHello, pair_hosts
from awgbot.core.link.model import Obf, PairLink
from awgbot.proto.release import LINE, VERSION
from awgbot.proto.types import Addr4, Port, WgKey, WgPriv

log = logging.getLogger("awgbot.agent.reserve")


def _key(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in v.split("."))[:3]
    except ValueError:
        return ()


def link_obf(obf: tw.Obf) -> Obf:
    """Обфускация из строки приглашения — в форму конфига (H — «нижняя-верхняя»)."""
    got = {k.lower(): v for k, v in tw.obfuscation(obf).items()}
    return Obf(jc=got["jc"], jmin=got["jmin"], jmax=got["jmax"], s1=got["s1"], s2=got["s2"], s3=got["s3"],
               s4=got["s4"], h1=got["h1"], h2=got["h2"], h3=got["h3"], h4=got["h4"])


class AcceptActs:
    def __init__(self, c: Ctx, view: View, reader: Reader) -> None:
        self._c = c
        self._view = view
        self._reader = reader

    def parse(self, token: str) -> tuple[str, awgp.Invite]:
        """Строка приглашения из текста — разобранной; отказы разбора — `PairRefused` кодом `AcceptRefusal`."""
        raw = awgp.find(token) or str(token or "").strip()
        try:
            return raw, awgp.decode(raw)
        except awgp.InviteError as e:
            if e.code == "not_token":
                raise PairRefused("not_token") from None
            if e.code == "form" and _newer(raw):
                raise PairRefused("newer_form") from None
            raise PairRefused("damaged") from None

    def accept_check(self, token: str) -> AcceptInfo:
        c = self._c
        _raw, tok = self.parse(token)
        if tok.expires <= int(c.clock.now().timestamp()):
            raise PairRefused("expired", expires=c.clock.moment(datetime.fromtimestamp(tok.expires, timezone.utc)))
        row = c.row()
        peer = c.store.peer()
        if peer is not None or row.step.startswith(GONE_STEP):
            raise PairRefused("paired", peer=peer.name if peer is not None else "")
        mine = c.data(row).invite
        if mine is not None and mine.id == tok.pair_id and (mine.role != "acceptor" or c.memory.of(mine.id)):
            # своя запись принявшего того же приглашения без памяти — её оборвал перезапуск: это повтор принятия
            raise PairRefused("own")
        rel = c.compat.release(tok.line)
        if rel is not None:
            raise PairRefused("release", need=rel[0])
        if not c.settings.get(READY):
            raise PairRefused("not_ready")
        gen = int(c.compat.mine(None).gen)
        if tok.awg_gen and gen and tok.awg_gen != gen:
            raise PairRefused("awg_gen", mine=gen, theirs=int(tok.awg_gen))
        if not tg_ready(c.identity, c.telegram):
            raise PairRefused("no_telegram")
        gw = self._reader.gw()
        warn: tuple[AcceptWarn, ...] = () if gw else ("no_gateway",)
        ask = bool(_key(tok.version) and _key(VERSION) and _key(tok.version) > _key(VERSION))
        return AcceptInfo(host=tok.host, port=Port(int(tok.pair_port)), version=tok.version, warn=warn, ask_version=ask,
                          has_gateway=gw)

    def accept_go(self, token: str, rf_via_mine: bool) -> Invite:
        c = self._c
        self.accept_check(token)
        _raw, tok = self.parse(token)
        old = c.invitation()
        if old is not None:
            was = c.link_now()
            if was is not None:
                self._rollback(was, "replaced")
            else:
                log.warning("резерв: линк прежнего приглашения не описан — не снят")
        cidr = net30(tok.peer_addr)
        link = PairLink(iface=LINK_IF, net=cidr, port=c.own_port(), pair_id=tok.pair_id)
        priv = b64(tok.peer_priv)
        try:
            c.host.join(link, WgPriv(priv), WgKey(b64(tok.inviter_pub)), f"{tok.host}:{tok.pair_port}",
                        link_obf(tok.obf))
        except LinkRefused as e:
            self._rollback(link, "join")
            raise PairRefused("link", step="join", code=e.code) from None
        except HostRefused:
            self._rollback(link, "join")
            raise
        own_priv, own_pub = sas.new_pair()
        me = self._reader.me()
        hello = PairHello(pair=tok.pair_id, eph=own_pub.hex(), name=me.name, version=VERSION, line=LINE, gen=me.gen,
                          ports=me.ports, bot=me.bot, gw=me.gw)
        joining = Joining(addr=Addr4(pair_hosts(cidr)[1]), cidr=cidr, host=tok.host, port=int(tok.pair_port),
                          version=tok.version, line=tok.line, hello=hello, key=wkeys.pair_key(priv), priv=own_priv,
                          pub=own_pub)
        body = Joined(id=tok.pair_id, expires=c.clock.moment(datetime.fromtimestamp(tok.expires, timezone.utc)),
                      host=tok.host, port=int(tok.pair_port), version=tok.version, line=tok.line,
                      rf_via_mine=bool(rf_via_mine), link=link)
        rid = c.in_tx(lambda cur: sent(c.send("button:accept_go", body, cur)))
        if not rid:
            self._rollback(link, "race")
            peer = c.store.peer()
            raise PairRefused("paired", peer=peer.name if peer is not None else "")
        c.memory.put(Live(id=tok.pair_id, role="acceptor", joining=joining))
        c.settings.put(RF_VIA_MINE, bool(rf_via_mine))
        try:
            c.firewall.sync()                             # карантин линка пары — сразу
        except Exception:
            self._cancel()
            raise
        log.info("резерв: принимаю приглашение %s… от %s", tok.pair_id[:4], tok.host)
        got = self._view.resource()
        assert got is not None
        return got

    def _rollback(self, link: PairLink, why: str) -> None:
        try:
            self._c.host.rollback(link)
        except (LinkRefused, HostRefused) as e:
            log.warning("резерв: линк пары не снят (%s): %s", why, getattr(e, "code", e))

    def _cancel(self) -> None:
        c = self._c
        inv = c.invitation()
        if inv is not None:
            c.in_tx(lambda cur: sent(c.send("button:invite_cancel", Cancel(id=inv.id, why="cancel"), cur)))


def _newer(raw: str) -> bool:
    """Кадр цел, а версия формата другая — «обнови бот» (разбор приглашения такие случаи не различает)."""
    try:
        tw.unwrap(awgp.PREFIX, raw, min_body=1)
    except tw.TokenError as e:
        return e.why == "newer"
    return False


__all__ = ["AcceptActs", "link_obf"]
