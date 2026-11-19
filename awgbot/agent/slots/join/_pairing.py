"""_pairing.py — сессии сопряжения для канала (`_ports.Pairing`): на каких линках слушать, ключ канала заявки,
первое слово шлюза и слова сессии.

`hello{join, eph, host}` → `join_eph{eph, server, line, slot, slot_name, until}`: у обеих сторон один код
(`wire/sas`), он живёт, пока жива сессия. Сессий на заявку — не больше `MAX_SESSIONS`, живая — одна (новая
вытесняет прежнюю, код меняется). Ключ заявки канал пробует, пока обычная сессия слота невозможна: до кода и после
кода, пока сторона сервера не переключилась на постоянные ключи (`hello` новым ключом — уже обычная сессия, она и
фиксирует переход). Шлюз другой линии и чужой формы сюда не доходит: канал отвечает ему сам, заявке — вариант
`refused_release` хода (у чужой формы — раз на заявку); заявка ждёт до срока.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import secrets
from typing import Final, Sequence

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.join import _accept, _close, _rec
from awgbot.agent.slots.model import SlotId
from awgbot.agent.slots.rekey import _flow, _link
from awgbot.agent.slots.rekey import _rec as rekey_rec
from awgbot.agent.wire import envelope, sas
from awgbot.agent.wire.gwchan.kinds import Json, Message
from awgbot.proto.errors import ApiError
from awgbot.proto.release import LINE, VERSION
from awgbot.proto.types import Addr4, IfName, Net4

log = logging.getLogger("awgbot.agent.slots")

_NAME_MAX: Final = 64                    # `slot_name` слова `join_eph` (форма `label`)


def _refused(why: str) -> list[Out]:
    return [("join_refused", {"why": why})]


def _endpoint(ctx: Ctx, link_if: str) -> str:
    """Адрес, с которого шлюз пришёл на линк заявки (по рукопожатию); не узнать — пусто."""
    try:
        peers = ctx.peers.show(IfName(link_if))
    except (HostRefused, ApiError):
        return ""
    ep = str(peers[0].endpoint or "") if peers else ""
    host = ep.rpartition(":")[0].strip("[]") if ":" in ep else ep
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        return ""


class Pairing:
    def __init__(self, ctx: Ctx, mem: _rec.Mem) -> None:
        self._ctx: Final = ctx
        self._mem: Final = mem

    def listen(self) -> list[tuple[SlotId, Net4]]:
        """Заявки, в которых сессия сопряжения возможна, — и с вышедшим сроком: приветствию после срока отвечает
        `opened` (`expired`), живая сессия после верного кода срок переживает; запись закрывает такт сроков."""
        c = self._ctx
        return [(SlotId(_rec.num(r, "slot")), Net4(str(r.get("cidr") or ""))) for r in _rec.all_recs(c)
                if r.get("state") in _rec.PAIRING and r.get("cidr")]

    def barred(self, slot: SlotId, link_if: IfName) -> bool:
        """Обычная сессия слота не открывается: слот в сопряжении (ключ канала — из ключей токена: его знает
        держатель токена). Можно только после переключения стороны сервера на постоянные ключи — `hello` новым
        ключом и есть фиксация. Записи нет — по штампу сопряжения в конфиге линка (запись снята сроком, а ключи
        токена ещё стоят); штамп не узнать — запрещена (шлюз придёт снова)."""
        c = self._ctx
        rec = _rec.get(c, slot)
        state = rec.get("state")
        if state in _rec.OPEN_OR_CLOSING:
            return True
        if state == "accepted":
            rk = rekey_rec.get(c, slot)
            return not (rk.get("state") == "switched" and rk.get("committed"))
        try:
            head = next((h for h in c.peers.heads() if str(h.name) == str(link_if)), None)
        except (HostRefused, ApiError) as e:
            log.warning("slots: штамп сопряжения линка %s не прочитан — обычная сессия не открыта: %s", link_if, e)
            return True
        return head is not None and bool(head.joining)

    def key(self, slot: SlotId) -> bytes | None:
        """Ключ канала заявки — пока обычная сессия слота невозможна; иначе `None`."""
        c = self._ctx
        rec = _rec.get(c, slot)
        state = rec.get("state")
        if not rec.get("id") or state not in _rec.OPEN_OR_CLOSING | {"accepted"}:
            return None
        if state == "accepted":
            rk = rekey_rec.get(c, slot)
            if rk.get("state") == "switched" and rk.get("committed"):
                return None                               # сторона сервера на постоянных ключах
        return _link.channel_key(c, str(rec.get("link_if") or ""))

    def opened(self, slot: SlotId, hello: Message, peer: Addr4) -> Sequence[Out]:
        c, mem = self._ctx, self._mem
        body = hello.body
        with c.live.lock:
            rec = _rec.get(c, slot)
            state = rec.get("state")
            if not rec.get("id") or str(body.get("join") or "") != rec.get("id") or state not in _rec.PAIRING:
                return _refused("gone")
            if _rec.expired(c, rec):
                # отказ шлюзу — словом сессии; линк назад — когда канал её закроет (`closed`)
                rec.update(state="closing", why="expired")
                _rec.put(c, slot, rec)
                return _refused("expired")
            if _rec.num(rec, "sessions") >= _rec.MAX_SESSIONS:
                return _refused("sessions")
            try:
                g_eph = envelope.unb64u(str(body.get("eph") or ""))
            except ValueError:
                g_eph = b""
            if len(g_eph) != 32:
                return _refused("bad")
            eph_print = hashlib.sha256(g_eph).hexdigest()
            if state == "accepted" and not hmac.compare_digest(str(rec.get("eph") or ""), eph_print):
                # после верного кода — только тот шлюз, чей код ввели: чужой `hello` с тем же токеном не получит ни
                # секретов, ни постоянных ключей
                return _refused("gone")
            rec["sessions"] = _rec.num(rec, "sessions") + 1
            addr = _endpoint(c, str(rec.get("link_if") or ""))
            host = str(body.get("host") or "")[:63]
            raw_eps = rec.get("endpoints")
            was: list[Json] = [a for a in raw_eps if isinstance(a, str)] if isinstance(raw_eps, list) else []
            if addr and addr not in was:
                rec["endpoints"] = [*was, addr][-_rec.HOSTS_KEEP:]
            if addr and host:
                names = rec.get("hosts")
                rec["hosts"] = {**(names if isinstance(names, dict) else {}), addr: host}
            s_priv, s_pub = sas.new_pair()
            k = sas.shared(s_priv, g_eph)
            join = str(rec["id"])
            mem.live[int(slot)] = {"sid": secrets.token_hex(4), "kp": sas.pair_key(join, k), "addr": addr,
                                   "eph": eph_print, "code": sas.code(join, int(slot), g_eph, s_pub, k)}
            event = "reconnected" if state in ("connected", "accepted") or _rec.num(rec, "sessions") > 1 \
                else "connected"
            eps = rec.get("endpoints")
            if isinstance(eps, list) and len(eps) > 1:
                event = "two_hosts"
            accepted = state == "accepted"
            if not accepted:
                rec["state"] = "connected"
            with c.store.tx():
                _rec.put(c, slot, rec)
                _rec.progress(c, event, rec)
        log.info("slots: сопряжение слота %s — сессия %s (%s)", slot, rec["sessions"], event)
        reply: dict[str, Json] = {"eph": envelope.b64u(s_pub), "server": VERSION, "line": LINE, "slot": int(slot),
                                  "slot_name": str(rec.get("name") or "")[:_NAME_MAX],
                                  "until": str(rec.get("expires") or "")}
        out: list[Out] = []
        if accepted:
            reply["accepted"] = True                      # код уже верный — шлюз ждёт `join_ok`
            out = list(_accept.secrets_out(c, mem, slot))
        return [("join_eph", reply), *out]

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]:
        if msg.kind == "link_ack":
            _flow.ack(self._ctx, _flow.Mem(), slot, msg.body)   # `link_go` уходит этой же сессии
        return ()

    def closed(self, slot: SlotId) -> None:
        """Сессия сопряжения закрылась: её код больше ничего не значит; заявку, помеченную к закрытию без
        операции (срок в приветствии), — закрыть сейчас."""
        self._mem.live.pop(int(slot), None)
        _close.closing(self._ctx, self._mem, slot)

    def refused(self, slot: SlotId, version: str | None, need: str) -> None:
        c = self._ctx
        with c.live.lock:
            rec = _rec.get(c, slot)
            if not rec.get("id"):
                return
            with c.store.tx():
                if version is None:
                    if rec.get("foreign_told") == rec.get("id"):
                        return                            # чужая форма — раз на заявку
                    rec["foreign_told"] = rec["id"]
                    _rec.put(c, slot, rec)
                _rec.progress(c, "refused_release", rec, version=version[:24] if version else None,
                              need=need[:24])


__all__ = ["Pairing"]
