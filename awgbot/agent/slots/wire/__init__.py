"""wire — договор слотов одним исполнителем: то, что выставляет сборка на провод.

Операции договора исполняют разные части модуля (линк — строки и экраны, пометка — снятие,
подпись и предпочтение, смена ключей, токен бота, канал — SMB и документ, сопряжение);
диспетчеру нужен один исполнитель на модуль, и этот собирает их, ничего не добавляя к телам.

На провод идут только операции с телом (`Served`): отзыва смены ключей у модуля ещё нет — его
вызов отвечает «нет такой операции», как любой другой незнакомой.

Чтения экранов слотов (карточка, строки «🛰 Шлюзы», расхождение, связь подсетей, слоты для «🔧 Сервис»,
шлюзы на прежнем аплинке, «SMB в туннеле») собирают виды договора из того же состояния, что строила
прежняя сборка экранов: экран показывает те же значения.
"""
from __future__ import annotations

from typing import Final, Literal, cast

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots import api
from awgbot.agent.slots.acts.model import BotMe, BotPut, BotState, LanPut, LanText, RekeyStarted, Removed
from awgbot.agent.slots.chan.ops import Chan
from awgbot.agent.slots.join.model import Candidate, Candidates, Issued, JoinClosed, JoinRec, JoinVerdict, JoinWait
from awgbot.agent.slots.join.ops import Join
from awgbot.agent.slots.link.ops import Link
from awgbot.agent.slots.mark.ops import Mark
from awgbot.agent.slots.model import (NO_SLOT, BotChoice, BotToken, Card, ChannelState, Drift, JoinId, JoinKind,
                                      Label, Named, NamedSlots, OldUplink, OldUplinks, PeerCard, PeerNets, PeerPair,
                                      Peers, PeersOff, Rekey, Slot, SlotId, Slots, SmbBlock, SmbTunnel)
from awgbot.agent.slots.peers.ops import Peers as GwPeers
from awgbot.agent.slots.rekey.ops import Rekey as RekeyOps
from awgbot.agent.slots.smb._smb import blocker
from awgbot.agent.slots.token.ops import Token
from awgbot.agent.slots.views.model import Overview
from awgbot.agent.slots.wire import _card
from awgbot.common.gwchan import gwsnapshot, id1
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4

__all__ = ["Served", "Wire"]

_BLOCKS: Final = ("resolver", "admin_dns", "filter")
_PEERS_OFF: Final = ("off", "transit", "few")
_PEER_STATES: Final = ("off", "few", "ok")


class Served:
    """Операции договора слотов, у которых есть тело: договор провода для диспетчера."""
    list = api.Api.list
    get = api.Api.get
    channel = api.Api.channel
    card = api.Api.card
    overview = api.Api.overview
    resolver = api.Api.resolver
    peers = api.Api.peers
    peer_nets = api.Api.peer_nets
    drift = api.Api.drift
    by_device = api.Api.by_device
    rekey_slots = api.Api.rekey_slots
    token_slots = api.Api.token_slots
    old_uplink = api.Api.old_uplink
    smb_tunnel = api.Api.smb_tunnel
    bot = api.Api.bot
    remove = api.Api.remove
    ping = api.Api.ping
    prefer = api.Api.prefer
    label = api.Api.label
    lan_nets = api.Api.lan_nets
    lan_mode = api.Api.lan_mode
    rekey_state = api.Api.rekey_state
    rekey = api.Api.rekey
    join = api.Api.join
    join_wait = api.Api.join_wait
    join_command = api.Api.join_command
    join_peek = api.Api.join_peek
    candidates = api.Api.candidates
    join_issue = api.Api.join_issue
    join_message = api.Api.join_message
    join_code = api.Api.join_code
    join_cancel = api.Api.join_cancel
    join_bot_put = api.Api.join_bot_put
    bot_put = api.Api.bot_put
    bot_off = api.Api.bot_off
    smb_tunnel_put = api.Api.smb_tunnel_put


def _no_slot() -> ApiError:
    return ApiError("failed", {"why": NO_SLOT})


class Wire:
    """Исполнитель договора слотов над частями модуля (см. шапку). Метод `list` — последним:
    его имя иначе закрыло бы в теле класса встроенный `list` аннотаций."""

    contract: Final = Served

    def __init__(self, *, link: Link, mark: Mark, rekey_ops: RekeyOps, token: Token, peers: GwPeers, chan: Chan,
                 join: Join) -> None:
        self._link: Final = link
        self._mark: Final = mark
        self._rekey: Final = rekey_ops
        self._token: Final = token
        self._peers: Final = peers
        self._chan: Final = chan
        self._join: Final = join

    # ── общее ───────────────────────────────────────────────────────────────
    def _row(self, slot: int) -> object:
        found = self._link.p.rows.gateway(int(slot))
        if found is None:
            raise _no_slot()
        return found

    def _snap_caps(self, slot: int) -> tuple[dict[str, object], list[str]]:
        """Снимок шлюза и возможности его канала — то, по чему экраны решают «шлюз без бота»."""
        nb = self._link.p.nb
        snap = nb.gwlink_snapshot(slot) if nb.has("gwlink_snapshot") else {}
        caps = nb.gwlink_agent_caps(slot) if nb.has("gwlink_agent_caps") else []
        return dict(snap or {}), list(caps or [])

    def _no_bot(self, slot: int) -> bool:
        """У шлюза слота своего бота нет — то же правило, что у уведомлений сервера."""
        snap, caps = self._snap_caps(slot)
        return bool(gwsnapshot.without_bot(self._token.off(slot), caps, snap))

    # ── чтения ──────────────────────────────────────────────────────────────
    def get(self, slot: SlotId) -> Slot:
        return self._link.get(slot)

    def channel(self, slot: SlotId) -> ChannelState:
        return self._chan.channel(slot)

    def card(self, slot: SlotId) -> Card:
        self._row(slot)
        try:
            st = self._link.screen_state(int(slot), lazy_ping=False, fleet=False)
        except ServiceError:                              # слот сняли между проверкой и сборкой
            raise _no_slot() from None
        snap, caps = self._snap_caps(int(slot))
        no_bot = bool(gwsnapshot.without_bot(self._token.off(int(slot)), caps, snap))
        return _card.card(self._link, st, no_bot=no_bot, unread=_card.attn(snap))

    def overview(self) -> Overview:
        # строки — те же записи `gateway_states`, из которых строит строки карточка; сопряжение
        # новых слотов — записи заявок: экран «🛰 Шлюзы» показывает то же, что прежняя сборка
        return Overview(rows=[_card.row(self._link, st) for st in self._link.gateway_states()],
                        joins=_card.joins(self._join.new_cards()))

    def resolver(self, slot: SlotId) -> Addr4 | None:
        addr = self._peers.resolver_addr(self._row(slot))
        return Addr4(addr) if addr else None

    def peers(self, slot: SlotId) -> Peers:
        self._row(slot)
        off = self._peers.peers_off(int(slot))
        h = self._link.p.h
        cards = [PeerCard(slot=int(g.id), name=_card.text(h.gw_name(g), 256), label=_card.text(g.label, 32),
                          twins=[_card.text(t, 64) for _r, t in h.lan_twins(g)])
                 for g in self._peers.transit() if int(g.id) != int(slot)]
        return Peers(off=cast(PeersOff, off if off in _PEERS_OFF else ""), cards=cards)

    def peer_nets(self) -> PeerNets:
        info = self._peers.peer_nets_info()
        state = info.get("state")
        pairs = [PeerPair(name=_card.text(name, 256), label=_card.text(label, 32), nets=[_card.text(n, 64) for n in nets])
                 for name, label, nets in info.get("pairs_named") or []]
        return PeerNets(state=cast(Literal["off", "few", "ok"], state if state in _PEER_STATES else "few"), pairs=pairs)

    def drift(self, slot: SlotId) -> Drift:
        self._row(slot)
        try:
            got = self._link.drift_view(int(slot))
        except ServiceError:
            raise _no_slot() from None
        return Drift(name=_card.text(got["name"], 256), lines=[_card.text(x, 4096) for x in got["lines"]],
                     n=_card.count(got["n"]))

    def by_device(self, device: DeviceId) -> SlotId | None:
        found = self._link.p.rows.gateway_by_device(int(device))
        return None if found is None else int(found.id)

    def rekey_slots(self) -> NamedSlots:
        return [Named(slot=int(s), name=_card.text(n, 256)) for s, n in self._rekey.slots()]

    def token_slots(self) -> NamedSlots:
        return [Named(slot=int(s), name=_card.text(n, 256)) for s, n in self._token.slots()]

    def old_uplink(self) -> OldUplinks:
        return [OldUplink(slot=int(s), name=_card.text(n, 256), bot=_card.bot(me), no_bot=self._no_bot(int(s)))
                for n, me, s in self._chan.cfg.old_uplink()]

    def smb_tunnel(self) -> SmbTunnel:
        why = blocker(self._chan)[1]
        return SmbTunnel(on=self._chan.smb.on(), blocked=cast(SmbBlock, why if why in _BLOCKS else ""))

    def bot(self, slot: SlotId) -> BotState:
        s = int(slot)
        snap, caps = self._snap_caps(s)
        off = bool(self._token.off(s))
        no_bot = bool(gwsnapshot.without_bot(off, caps, snap))
        # убрать бота можно только у шлюза новой формы канала: прежний раздела «без бота» не поймёт
        return BotState(token=bool(self._link.p.h.gw_bot_token(s)), off=off, no_bot=no_bot,
                        removable=id1.CAP in set(caps) and not no_bot)

    # ── действия ────────────────────────────────────────────────────────────
    def remove(self, slot: SlotId) -> Removed:
        return self._mark.remove(slot)

    def ping(self, slot: SlotId) -> int | None:
        self._row(slot)
        try:
            return self._link.ping(int(slot))
        except ServiceError:                              # слот сняли между проверкой и замером
            raise _no_slot() from None

    def prefer(self, slot: SlotId | None) -> None:
        self._mark.prefer(slot)

    def label(self, slot: SlotId, label: Label) -> None:
        self._mark.label(slot, label)

    def lan_nets(self, slot: SlotId, text: LanText) -> LanPut:
        return self._mark.lan_nets(slot, text)

    def lan_mode(self, slot: SlotId, on: bool) -> None:
        self._peers.lan_mode(slot, on)

    def rekey_state(self, slot: SlotId) -> Rekey:
        return self._rekey.rekey_state(slot)

    def rekey(self, slot: SlotId) -> RekeyStarted:
        return self._rekey.rekey(slot)

    def join(self, slot: SlotId) -> JoinRec | None:
        return self._join.join(slot)

    def join_wait(self, slot: SlotId, join: JoinId) -> JoinWait:
        return self._join.join_wait(slot, join)

    def join_command(self, slot: SlotId, join: JoinId) -> str:
        return self._join.join_command(slot, join)

    def join_peek(self) -> SlotId:
        return self._join.join_peek()

    def candidates(self) -> Candidates:
        return [Candidate(id=int(d.id), name=_card.text(d.name, 256), address=Addr4(str(d.address)))
                for d in self._mark.candidates()]

    def join_issue(self, kind: JoinKind, slot: SlotId | None, device: DeviceId | None,
                   bot: BotChoice) -> Issued:
        return self._join.join_issue(kind, slot, device, bot)

    def join_message(self, slot: SlotId, chat: int, message: int) -> None:
        self._join.join_message(slot, chat, message)

    def join_code(self, slot: SlotId, join: JoinId, code: str) -> JoinVerdict:
        return self._join.join_code(slot, join, code)

    def join_cancel(self, slot: SlotId, join: JoinId) -> JoinClosed | None:
        return self._join.join_cancel(slot, join)

    def join_bot_put(self, slot: SlotId, token: BotToken, me: BotMe | None = None) -> None:
        self._token.join_bot_put(slot, token, me)

    def bot_put(self, slot: SlotId, token: BotToken, me: BotMe | None = None) -> BotPut:
        return self._token.bot_put(slot, token, me)

    def bot_off(self, slot: SlotId) -> bool:
        return self._token.bot_off(slot)

    def smb_tunnel_put(self, on: bool) -> bool:
        return self._chan.smb_tunnel_put(on)

    def list(self) -> Slots:
        return self._link.list()
