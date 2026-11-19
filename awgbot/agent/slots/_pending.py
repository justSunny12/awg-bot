"""_pending.py — части модуля slots, чьих тел ещё нет: одно исполнение протокола на часть (`_ports.py`).

Каждый вызов операции или шага такой части — `NotImplementedError` с именем порции, которая напишет тело;
объявления ядру (такты, задачи, реакции на настройки) у неё пусты, чтобы модуль собирался. Автор порции
пишет свою часть в её подпакете, ставит её строкой в `build.py` и убирает свой класс отсюда; последний
убирает файл.
"""
from __future__ import annotations

from typing import Callable, Mapping, Sequence

from awgbot.agent.access.model import DeviceId
from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.kernel.sched import Job, Task
from awgbot.agent.slots._ports import Out, Pairing, Words
from awgbot.agent.slots.model import (Bot, BotChoice, BotPut, BotToken, Candidate, Cfg, Channel, ChannelPorts, Code,
                                      Drift, FeedsHeld, FeedText, Issued, Join, JoinClosed, JoinId, JoinKind,
                                      JoinVerdict, JoinWait, Keep, KeepBlock, Lan, LanPut, LanText, Link, LinkFact,
                                      LinkState, OldUplink, OwnLists, PeerNets, Peers, Rekey, RekeyStarted, SlotId,
                                      Smb, SmbTunnel)
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.proto.types import Addr4, Moment, Net4, WgKey


def _todo(portion: str, op: str) -> NotImplementedError:
    return NotImplementedError(f"slots: {op} — тело порции {portion}")


class PendingLink:
    """`_ports.LinkPart` — порция S2."""

    def links(self) -> list[Link]:
        raise _todo("S2", "link.links")

    def link(self, slot: SlotId) -> Link:
        raise _todo("S2", "link.link")

    def link_state(self, slot: SlotId) -> LinkState:
        raise _todo("S2", "link.link_state")

    def ping(self, slot: SlotId) -> int | None:
        raise _todo("S2", "link.ping")

    def fw_links(self) -> list[LinkFact]:
        raise _todo("S2", "link.fw_links")

    def drop(self, slot: SlotId, link_if: str, link_port: int, link_cidr: str, first: bool) -> None:
        raise _todo("S2", "link.drop")

    def tidy(self) -> None:
        raise _todo("S2", "link.tidy")


class PendingLan:
    """`_ports.LanPart` — порция S3."""

    def lan(self, slot: SlotId) -> Lan:
        raise _todo("S3", "lan.lan")

    def lan_space(self) -> Net4 | None:
        raise _todo("S3", "lan.lan_space")

    def lan_twins(self) -> list[Net4]:
        raise _todo("S3", "lan.lan_twins")

    def peers(self, slot: SlotId) -> Peers:
        raise _todo("S3", "lan.peers")

    def peer_nets(self) -> PeerNets:
        raise _todo("S3", "lan.peer_nets")

    def lan_nets(self, slot: SlotId, text: LanText) -> LanPut:
        raise _todo("S3", "lan.lan_nets")

    def lan_mode(self, slot: SlotId, on: bool) -> None:
        raise _todo("S3", "lan.lan_mode")

    def ensure(self) -> None:
        raise _todo("S3", "lan.ensure")

    def tick(self) -> None:
        raise _todo("S3", "lan.tick")


class PendingCfg:
    """`_ports.CfgPart` — порция S4."""

    def cfg(self, slot: SlotId) -> Cfg:
        raise _todo("S4", "cfg.cfg")

    def drift(self, slot: SlotId) -> Drift:
        raise _todo("S4", "cfg.drift")

    def channel_ports(self) -> ChannelPorts:
        raise _todo("S4", "cfg.channel_ports")

    def old_uplink(self) -> list[OldUplink]:
        raise _todo("S4", "cfg.old_uplink")

    def settle(self, slot: SlotId | None) -> None:
        raise _todo("S4", "cfg.settle")

    def deliver(self, slot: SlotId | None) -> None:
        raise _todo("S4", "cfg.deliver")

    def deliver_tick(self) -> Moment | None:
        raise _todo("S4", "cfg.deliver_tick")

    def drift_tick(self) -> None:
        raise _todo("S4", "cfg.drift_tick")

    def words(self) -> Words:
        raise _todo("S4", "cfg.words")

    def reacts(self) -> Mapping[str, Callable[[], None]]:
        return {}


class PendingGw:
    """`_ports.GwPart` — порция S5."""

    def smb(self, slot: SlotId) -> Smb:
        raise _todo("S5", "gw.smb")

    def smb_tunnel(self) -> SmbTunnel:
        raise _todo("S5", "gw.smb_tunnel")

    def smb_tunnel_put(self, on: bool) -> bool:
        raise _todo("S5", "gw.smb_tunnel_put")

    def smb_sync(self) -> bool:
        raise _todo("S5", "gw.smb_sync")

    def own_lists(self, slot: SlotId) -> OwnLists:
        raise _todo("S5", "gw.own_lists")

    def keep(self, slot: SlotId) -> Keep:
        raise _todo("S5", "gw.keep")

    def keep_block(self, slot: SlotId) -> KeepBlock | None:
        raise _todo("S5", "gw.keep_block")

    def keep_device_moved(self, slot: SlotId, old_pub: WgKey, new_pub: WgKey) -> None:
        raise _todo("S5", "gw.keep_device_moved")

    def feeds_put(self, domains: FeedText, nets: list[Net4], checked_at: Moment | None) -> bool:
        raise _todo("S5", "gw.feeds_put")

    def feeds(self) -> FeedsHeld:
        raise _todo("S5", "gw.feeds")

    def srv_ep(self, slot: SlotId) -> Addr4 | None:
        raise _todo("S5", "gw.srv_ep")

    def removed(self, slot: SlotId, last: bool) -> None:
        raise _todo("S5", "gw.removed")

    def smb_tick(self) -> None:
        raise _todo("S5", "gw.smb_tick")

    def words(self) -> Words:
        raise _todo("S5", "gw.words")


class PendingPairing:
    """`_ports.Pairing` — порция S6."""

    def listen(self) -> list[tuple[SlotId, Net4]]:
        raise _todo("S6", "pairing.listen")

    def key(self, slot: SlotId) -> bytes | None:
        raise _todo("S6", "pairing.key")

    def opened(self, slot: SlotId, hello: Message, peer: Addr4) -> Sequence[Out]:
        raise _todo("S6", "pairing.opened")

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]:
        raise _todo("S6", "pairing.word")

    def closed(self, slot: SlotId) -> None:
        raise _todo("S6", "pairing.closed")

    def refused(self, slot: SlotId, version: str | None, need: str) -> None:
        raise _todo("S6", "pairing.refused")


class PendingJoin:
    """`_ports.JoinPart` — порция S6."""

    def joins(self) -> list[Join]:
        raise _todo("S6", "join.joins")

    def join(self, slot: SlotId) -> Join | None:
        raise _todo("S6", "join.join")

    def join_wait(self, slot: SlotId, join: JoinId) -> JoinWait:
        raise _todo("S6", "join.join_wait")

    def join_command(self, slot: SlotId, join: JoinId) -> str | None:
        raise _todo("S6", "join.join_command")

    def join_peek(self) -> SlotId:
        raise _todo("S6", "join.join_peek")

    def candidates(self) -> list[Candidate]:
        raise _todo("S6", "join.candidates")

    def join_issue(self, kind: JoinKind, slot: SlotId | None, device: DeviceId | None, bot: BotChoice) -> Issued:
        raise _todo("S6", "join.join_issue")

    def join_code(self, slot: SlotId, join: JoinId, code: Code) -> JoinVerdict:
        raise _todo("S6", "join.join_code")

    def join_cancel(self, slot: SlotId, join: JoinId) -> JoinClosed | None:
        raise _todo("S6", "join.join_cancel")

    def forget(self, slot: SlotId) -> None:
        raise _todo("S6", "join.forget")

    def tick(self) -> None:
        raise _todo("S6", "join.tick")

    def pairing(self) -> Pairing:
        raise _todo("S6", "join.pairing")


class PendingRekey:
    """`_ports.RekeyPart` — порция S7."""

    def rekey_state(self, slot: SlotId) -> Rekey:
        raise _todo("S7", "rekey.rekey_state")

    def rekey_slots(self) -> list[SlotId]:
        raise _todo("S7", "rekey.rekey_slots")

    def rekey(self, slot: SlotId) -> RekeyStarted:
        raise _todo("S7", "rekey.rekey")

    def rekey_cancel(self, slot: SlotId) -> None:
        raise _todo("S7", "rekey.rekey_cancel")

    def abort(self, slot: SlotId) -> None:
        raise _todo("S7", "rekey.abort")

    def boot(self) -> None:
        raise _todo("S7", "rekey.boot")

    def tick(self) -> None:
        raise _todo("S7", "rekey.tick")

    def i1_tick(self) -> None:
        raise _todo("S7", "rekey.i1_tick")

    def words(self) -> Words:
        raise _todo("S7", "rekey.words")


class PendingBot:
    """`_ports.BotPart` — порция S7."""

    def bot(self, slot: SlotId) -> Bot:
        raise _todo("S7", "bot.bot")

    def token_slots(self) -> list[SlotId]:
        raise _todo("S7", "bot.token_slots")

    def bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None) -> BotPut:
        raise _todo("S7", "bot.bot_put")

    def bot_off(self, slot: SlotId) -> bool:
        raise _todo("S7", "bot.bot_off")

    def join_bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None) -> None:
        raise _todo("S7", "bot.join_bot_put")


class PendingChannel:
    """`_ports.ChannelPart` — порция S8."""

    def channels(self) -> list[Channel]:
        raise _todo("S8", "channel.channels")

    def channel(self, slot: SlotId) -> Channel:
        raise _todo("S8", "channel.channel")

    def channel_alive(self, slot: SlotId) -> bool:
        raise _todo("S8", "channel.channel_alive")

    def say(self, slot: SlotId, kind: Kind, body: Mapping[str, Json]) -> bool:
        raise _todo("S8", "channel.say")

    def send(self, slot: SlotId, kind: Kind, body: Mapping[str, Json]) -> bool:
        raise _todo("S8", "channel.send")

    def role(self, slot: SlotId | None) -> None:
        raise _todo("S8", "channel.role")

    def drop(self, slot: SlotId) -> None:
        raise _todo("S8", "channel.drop")

    def jobs(self) -> tuple[Job, ...]:
        return ()

    def tasks(self) -> tuple[Task, ...]:
        return ()


__all__ = ["PendingBot", "PendingCfg", "PendingChannel", "PendingGw", "PendingJoin", "PendingLan", "PendingLink",
           "PendingPairing", "PendingRekey"]
