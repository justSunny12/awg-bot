"""model — типы договора модуля slots (роль сервера): слоты шлюзов, их линки, канал конфигурации, документ,
сопряжение, смена ключей, локальные сети и службы за шлюзами, бот шлюза.

Пакет из трёх частей по порогу 500 строк: `_base.py` (идентификаторы, настройки, слот, линк, канал, документ,
факты для верхних, коды отказов), `_lan.py` (локальные сети, службы, свои списки, копия настроек), `_join.py`
(бот шлюза, сопряжение, итоги действий). Соседи и бот импортируют только `awgbot.agent.slots.model` — имена ниже.
"""
from __future__ import annotations

from awgbot.agent.slots.model._base import (BOT, BOT_TOKENS, FEED_NETS_MAX, CHANNEL_PORT, DEVICE, FILTER, FLEET,
                                            GATEWAYS_MAX, GW_INTERFACE, JOIN_BOT_TOKENS, JOIN_TRIES, JOINED,
                                            JOINING, LAN_NEEDED,
                                            LAN_REFUSED, LAN_SPACE, LAN_SUBNETS_MAX, LIMIT, LINK_CIDRS, LINK_PORTS,
                                            INSTALLING, LINE, NO_ADMIN, NO_DEVICE, NO_SLOT,
                                            REKEY_ACTIVE, RELEASE,
                                            SETTINGS, SLOTS_MAX, SMB, SMB_TUNNEL, SWITCH, BotBad, BotIdent, BotToken,
                                            CanAdd, Cfg, CfgFailed, Channel, ChannelFault, ChannelPorts, Code,
                                            Delivery, DeliveryState, DeviceBad, Drift, DriftItem, DriftKey,
                                            DriftKind, Fault, FeedsHeld, FeedText, GwReason, I1, JoinClose, JoinId,
                                            JoinKind, JoinRelease, JoinResult, JoinState, JoinStep, JoinWait,
                                            KeepBlock, KeyPrint, Label, LanText, Link, LinkFact, LinkState,
                                            Name, OtherLine, PeerNetsSeen, Ping, Print, Rekey, RekeyAuto, RekeyFail, RekeyStage,
                                            Slot, SlotId, SlotRoute, Unbuilt, Value, Version, WRITE)
from awgbot.agent.slots.model._join import (Bot, BotPut, Candidate, Issued, Join, JoinClosed,
                                            JoinHost, JoinVerdict, OldUplink, RekeyStarted, Removed, Revert)
from awgbot.agent.slots.model._lan import (Keep, Lan, LanIssue, LanIssueKind, LanPut, LanRefused, OwnLists,
                                           OwnRejected, Peer, PeerNets, Peers, PeersOff, Smb, SmbBlock, SmbTunnel,
                                           Space, SpaceProblem, Twin)

__all__ = ["BOT", "BOT_TOKENS", "Bot", "BotBad", "BotIdent", "BotPut", "BotToken", "CHANNEL_PORT",
           "CanAdd", "Candidate", "Cfg", "CfgFailed", "Channel", "ChannelFault", "ChannelPorts", "Code", "DEVICE",
           "Delivery", "DeliveryState", "DeviceBad", "Drift", "DriftItem", "DriftKey", "DriftKind", "FEED_NETS_MAX",
           "FILTER", "FLEET", "Fault", "FeedText", "FeedsHeld", "GATEWAYS_MAX", "GW_INTERFACE", "GwReason", "I1",
           "JOIN_BOT_TOKENS",
           "INSTALLING", "Issued", "JOINED", "JOINING", "JOIN_TRIES", "Join", "JoinClose", "JoinClosed", "JoinHost",
           "JoinId", "JoinKind", "JoinRelease", "JoinResult", "JoinState", "JoinStep", "JoinVerdict", "JoinWait",
           "Keep", "KeepBlock", "KeyPrint", "LAN_NEEDED", "LAN_REFUSED", "LAN_SPACE", "LAN_SUBNETS_MAX", "LIMIT",
           "LINE", "LINK_CIDRS", "LINK_PORTS", "Label", "Lan", "LanIssue", "LanIssueKind", "LanPut", "LanRefused",
           "LanText", "Link", "LinkFact", "LinkState", "NO_ADMIN", "NO_DEVICE", "NO_SLOT", "Name",
           "OldUplink", "OtherLine", "OwnLists", "OwnRejected", "Peer", "PeerNets", "PeerNetsSeen", "Peers", "PeersOff",
           "Ping", "Print", "REKEY_ACTIVE", "RELEASE", "Rekey", "RekeyAuto", "RekeyFail", "RekeyStage", "RekeyStarted",
           "Removed", "Revert", "SETTINGS", "SLOTS_MAX", "SMB", "SMB_TUNNEL", "SWITCH", "Slot", "SlotId", "SlotRoute",
           "Smb", "SmbBlock", "SmbTunnel", "Space", "SpaceProblem", "Twin", "Unbuilt", "Value", "Version", "WRITE",
           "annotations"]
