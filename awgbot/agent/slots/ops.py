"""ops.py — исполнитель договора slots (`api.Api`): один на модуль, публичного вне `Api` нет.

Операции основы (слот как запись, «голая карточка», снимок, доверенные адреса, вход документа от верхних)
исполняются здесь; прочие — частью, которой они принадлежат (`_ports.py`), тем же вызовом. Порция каждой
операции — таблица в докстроке `build.py`.

Основа сама: перечень и строка слота, потолок, линк обвязки, слот устройства, предпочтительный, подпись, снятие,
переезд слота на другую запись, «обновить» карточки чужой линии, последний снимок, адреса, которым доверяют
шлюзы, «вход документа изменился» верхнего (`channel_touch`: пересчёт и доставка — частью документа, слово
`role` — каналом).
"""
from __future__ import annotations

import builtins
import ipaddress
from typing import Annotated, Final, Mapping

from awgbot.agent.access.model import DeviceId
from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.slots import _bare, _numbers, _remove, _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import (FEED_NETS_MAX, Bot, BotChoice, BotPut, BotToken, CanAdd, Candidate, Cfg,
                                      Channel, ChannelPorts, Code, Drift, FeedsHeld, FeedText, Issued, Join,
                                      JoinClosed, JoinId, JoinKind, JoinVerdict, JoinWait, Keep, KeepBlock, Label,
                                      Lan, LanPut, LanText, Link, LinkFact, LinkState, OldUplink, OwnLists, PeerNets,
                                      Peers, Rekey, RekeyStarted, Removed, Slot, SlotId, Smb, SmbTunnel)
from awgbot.agent.wire.gwchan.kinds import Json, Kind
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.types import Addr4, IfName, Max, Moment, Net4, Port, WgKey


class Slots:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    # ── слоты (основа) ───────────────────────────────────────────────────────
    def list(self) -> builtins.list[Slot]:
        c = self._ctx
        with c.store.snapshot():
            rows = c.store.rows.all()
            names = _slot.device_names(c) if rows else {}
            return [_slot.to_slot(c, r, names) for r in rows]

    def get(self, slot: SlotId) -> Slot:
        c = self._ctx
        with c.store.snapshot():
            row = _slot.row_of(c, slot)
            return _slot.to_slot(c, row, {row.device: _slot.device_name(c, row.device)})

    def can_add(self) -> CanAdd:
        return _numbers.can_add(self._ctx)

    def base_link(self) -> IfName | None:
        got = _slot.base_link(self._ctx)
        return None if got is None else IfName(got)

    def by_device(self, device: DeviceId) -> SlotId | None:
        c = self._ctx
        ids = [int(d.id) for d in c.devices.pair(device)] or [int(device)]
        row = c.store.rows.of_devices(ids)
        return None if row is None else SlotId(row.id)

    def prefer(self, slot: SlotId | None) -> None:
        c = self._ctx
        with c.store.tx(immediate=True):
            if slot is not None:
                _slot.row_of(c, slot)
            c.store.rows.preferred_put(None if slot is None else int(slot))

    def label(self, slot: SlotId, label: Label) -> None:
        c = self._ctx
        with c.store.tx(immediate=True):
            _slot.row_of(c, slot)
            c.store.rows.label_put(int(slot), _slot.label_norm(label))
        _slot.later("слово role", lambda: c.parts.channel.role(slot))

    def remove(self, slot: SlotId) -> Removed:
        return _remove.remove(self._ctx, slot)

    def device_put(self, slot: SlotId, device: DeviceId) -> None:
        c = self._ctx
        with c.live.lock, c.store.tx(immediate=True):
            _slot.row_of(c, slot)
            c.store.rows.device_put(int(slot), int(device))
        _slot.later("документ", lambda: self._document(slot))

    def _document(self, slot: SlotId) -> None:
        self._ctx.parts.cfg.settle(slot)
        self._ctx.parts.cfg.deliver(slot)

    def update_start(self, slot: SlotId) -> None:
        _bare.update_start(self._ctx, slot)

    def snapshot(self, slot: SlotId) -> Snapshot | None:
        _slot.row_of(self._ctx, slot)
        return self._ctx.store.state.snap(int(slot))

    def trusted_addresses(self) -> builtins.list[Addr4]:
        """Шлюзы доверяют адресу, а не устройству (адреса администратора в обвязке шлюза): по снимку каждого
        слота — то, что реально стоит у шлюза; шлюз, подключаемый командой, до документа их не знает."""
        c = self._ctx
        out: set[str] = set()
        with c.store.snapshot():
            for row in c.store.rows.all():
                snap = c.store.state.snap(row.id)
                if snap is None or snap.bundle is None:
                    continue
                for word in str(snap.bundle.get("admin_ips") or "").split():
                    try:
                        out.add(str(ipaddress.IPv4Address(word)))
                    except ValueError:
                        continue
        return [Addr4(a) for a in sorted(out, key=lambda a: ipaddress.IPv4Address(a))]

    def channel_touch(self, slot: SlotId | None = None) -> None:
        c = self._ctx
        if slot is not None:
            _slot.row_of(c, slot)
        c.parts.cfg.settle(slot)
        c.parts.cfg.deliver(slot)
        c.parts.channel.role(slot)

    # ── линк ─────────────────────────────────────────────────────────────────
    def links(self) -> builtins.list[Link]:
        return self._ctx.parts.link.links()

    def link(self, slot: SlotId) -> Link:
        return self._ctx.parts.link.link(slot)

    def link_state(self, slot: SlotId) -> LinkState:
        return self._ctx.parts.link.link_state(slot)

    def ping(self, slot: SlotId) -> int | None:
        return self._ctx.parts.link.ping(slot)

    def fw_links(self) -> builtins.list[LinkFact]:
        return self._ctx.parts.link.fw_links()

    # ── смена ключей линка ───────────────────────────────────────────────────
    def rekey_state(self, slot: SlotId) -> Rekey:
        return self._ctx.parts.rekey.rekey_state(slot)

    def rekey_slots(self) -> builtins.list[SlotId]:
        return self._ctx.parts.rekey.rekey_slots()

    def rekey(self, slot: SlotId) -> RekeyStarted:
        return self._ctx.parts.rekey.rekey(slot)

    def rekey_cancel(self, slot: SlotId) -> None:
        self._ctx.parts.rekey.rekey_cancel(slot)

    # ── канал конфигурации ───────────────────────────────────────────────────
    def channels(self) -> builtins.list[Channel]:
        return self._ctx.parts.channel.channels()

    def channel(self, slot: SlotId) -> Channel:
        return self._ctx.parts.channel.channel(slot)

    def channel_alive(self, slot: SlotId) -> bool:
        return self._ctx.parts.channel.channel_alive(slot)

    def say(self, slot: SlotId, kind: Kind, body: Mapping[str, Json]) -> bool:
        return self._ctx.parts.channel.say(slot, kind, body)

    # ── документ ─────────────────────────────────────────────────────────────
    def cfg(self, slot: SlotId) -> Cfg:
        return self._ctx.parts.cfg.cfg(slot)

    def drift(self, slot: SlotId) -> Drift:
        return self._ctx.parts.cfg.drift(slot)

    def channel_ports(self) -> ChannelPorts:
        return self._ctx.parts.cfg.channel_ports()

    def channel_port(self) -> Port:
        return self._ctx.parts.cfg.channel_port()

    def old_uplink(self) -> builtins.list[OldUplink]:
        return self._ctx.parts.cfg.old_uplink()

    # ── локальные сети ───────────────────────────────────────────────────────
    def lan(self, slot: SlotId) -> Lan:
        return self._ctx.parts.lan.lan(slot)

    def lan_space(self) -> Net4 | None:
        return self._ctx.parts.lan.lan_space()

    def lan_twins(self) -> builtins.list[Net4]:
        return self._ctx.parts.lan.lan_twins()

    def peers(self, slot: SlotId) -> Peers:
        return self._ctx.parts.lan.peers(slot)

    def peer_nets(self) -> PeerNets:
        return self._ctx.parts.lan.peer_nets()

    def lan_nets(self, slot: SlotId, text: LanText) -> LanPut:
        return self._ctx.parts.lan.lan_nets(slot, text)

    def lan_mode(self, slot: SlotId, on: bool) -> None:
        self._ctx.parts.lan.lan_mode(slot, on)

    # ── что шлюз сообщает и что ему раздают ──────────────────────────────────
    def feeds_put(self, domains: FeedText, nets: Annotated[builtins.list[Net4], Max(FEED_NETS_MAX)],
                  checked_at: Moment | None) -> bool:
        return self._ctx.parts.gw.feeds_put(domains, nets, checked_at)

    def feeds(self) -> FeedsHeld:
        return self._ctx.parts.gw.feeds()

    def smb(self, slot: SlotId) -> Smb:
        return self._ctx.parts.gw.smb(slot)

    def smb_tunnel(self) -> SmbTunnel:
        return self._ctx.parts.gw.smb_tunnel()

    def smb_tunnel_put(self, on: bool) -> bool:
        return self._ctx.parts.gw.smb_tunnel_put(on)

    def smb_sync(self) -> bool:
        return self._ctx.parts.gw.smb_sync()

    def own_lists(self, slot: SlotId) -> OwnLists:
        return self._ctx.parts.gw.own_lists(slot)

    def keep(self, slot: SlotId) -> Keep:
        return self._ctx.parts.gw.keep(slot)

    def keep_block(self, slot: SlotId) -> KeepBlock | None:
        return self._ctx.parts.gw.keep_block(slot)

    def keep_device_moved(self, slot: SlotId, old_pub: WgKey, new_pub: WgKey) -> None:
        self._ctx.parts.gw.keep_device_moved(slot, old_pub, new_pub)

    # ── сопряжение ───────────────────────────────────────────────────────────
    def joins(self) -> builtins.list[Join]:
        return self._ctx.parts.join.joins()

    def join(self, slot: SlotId) -> Join | None:
        return self._ctx.parts.join.join(slot)

    def join_wait(self, slot: SlotId, join: JoinId) -> JoinWait:
        return self._ctx.parts.join.join_wait(slot, join)

    def join_command(self, slot: SlotId, join: JoinId) -> str | None:
        return self._ctx.parts.join.join_command(slot, join)

    def join_peek(self) -> SlotId:
        return self._ctx.parts.join.join_peek()

    def candidates(self) -> builtins.list[Candidate]:
        return self._ctx.parts.join.candidates()

    def join_issue(self, kind: JoinKind, slot: SlotId | None, device: DeviceId | None, bot: BotChoice) -> Issued:
        return self._ctx.parts.join.join_issue(kind, slot, device, bot)

    def join_code(self, slot: SlotId, join: JoinId, code: Code) -> JoinVerdict:
        return self._ctx.parts.join.join_code(slot, join, code)

    def join_cancel(self, slot: SlotId, join: JoinId) -> JoinClosed | None:
        return self._ctx.parts.join.join_cancel(slot, join)

    # ── бот шлюза ────────────────────────────────────────────────────────────
    def join_bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None = None) -> None:
        self._ctx.parts.bot.join_bot_put(slot, token, me)

    def bot(self, slot: SlotId) -> Bot:
        return self._ctx.parts.bot.bot(slot)

    def token_slots(self) -> builtins.list[SlotId]:
        return self._ctx.parts.bot.token_slots()

    def bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None = None) -> BotPut:
        return self._ctx.parts.bot.bot_put(slot, token, me)

    def bot_off(self, slot: SlotId) -> bool:
        return self._ctx.parts.bot.bot_off(slot)


__all__ = ["Slots"]
