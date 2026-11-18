"""ops.py — исполнение операций модуля link над частями модуля: линк слота — `slot.py`, линк
пары — `pair.py`, обвязка шлюза — `gw.py` (её параметры — `gw_env.py`, итог и стоящие конфиги —
`gw_state.py`), линк шлюза к резерву — `rsv.py`."""
from __future__ import annotations

from typing import Final

from awgbot.core.iface.model import ConfStage
from awgbot.core.job.model import Started
from awgbot.core.link.gw import GwLink
from awgbot.core.link.gw_env import GwEnvFile
from awgbot.core.link.gw_state import GwStateFiles
from awgbot.core.link.model import (Conf, ConfKind, Endpoint, GwApplyHow, GwEnv, GwEnvKey, GwEnvPut, GwJoinHow,
                                    GwLinkHow, GwState, GwUplinkBeginHow, GwUplinkEndHow, I1, JoinId, Obf, PairJoinHow,
                                    PairLink, PairPeerHow, PairRekeyHow, PairRekeyStep, PairRollbackHow, PairSecret,
                                    PairStaged, PairState, RsvPutHow, RsvPutStep, RsvReassertHow, RsvState, RsvTgHow,
                                    RsvUpHow, SlotJoinHow, SlotJoinStep, SlotLink, SlotPing, SlotPutHow, SlotPutStep,
                                    SlotRekeyHow, SlotRekeyStep, SlotResetHow, SlotRollbackHow, Transfer, UplinkKeys)
from awgbot.core.link.pair import Pair
from awgbot.core.link.rsv import Rsv
from awgbot.core.link.slot import Slot
from awgbot.core.model import Ran
from awgbot.proto.types import Addr4, IfName, Moment, Net4, Port, WgKey, WgPriv


class Link:
    def __init__(self, slot: Slot, pair: Pair, gw: GwLink, env: GwEnvFile, state: GwStateFiles, rsv: Rsv) -> None:
        self._slot: Final = slot
        self._pair: Final = pair
        self._gw: Final = gw
        self._env: Final = env
        self._state: Final = state
        self._rsv: Final = rsv

    # ── линк слота ──────────────────────────────────────────────────────────
    def slot_put(self, link: SlotLink, step: SlotPutStep) -> Ran[SlotPutHow]:
        return self._slot.put(link, step)

    def slot_join(self, link: SlotLink, step: SlotJoinStep, join: JoinId | None = None,
                  replace: bool = False) -> Ran[SlotJoinHow]:
        return self._slot.join(link, step, join, replace)

    def slot_rekey(self, link: SlotLink, step: SlotRekeyStep, i1: I1 | None = None) -> Ran[SlotRekeyHow]:
        return self._slot.rekey(link, step, i1)

    def slot_reset(self, link: SlotLink) -> Ran[SlotResetHow]:
        return self._slot.reset(link)

    def slot_rollback(self, link: SlotLink) -> Ran[SlotRollbackHow]:
        return self._slot.rollback(link)

    def slot_side(self, iface: IfName, stage: ConfStage = "live") -> Conf:
        return self._slot.side(iface, stage)

    def slot_ping(self, iface: IfName, count: int = 3) -> SlotPing:
        return self._slot.ping(iface, count)

    # ── линк пары ───────────────────────────────────────────────────────────
    def pair_stage(self, link: PairLink) -> PairStaged:
        return self._pair.stage(link)

    def pair_join(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, endpoint: Endpoint, obf: Obf) -> Ran[PairJoinHow]:
        return self._pair.join(link, priv, peer_pub, endpoint, obf)

    def pair_peer_put(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, psk: WgPriv | None,
                      obf: Obf) -> Ran[PairPeerHow]:
        return self._pair.peer_put(link, priv, peer_pub, psk, obf)

    def pair_endpoint_put(self, link: PairLink, endpoint: Endpoint) -> Ran[PairPeerHow]:
        return self._pair.endpoint_put(link, endpoint)

    def pair_rekey_stage(self, link: PairLink) -> PairStaged:
        return self._pair.rekey_stage(link)

    def pair_rekey(self, link: PairLink, step: PairRekeyStep) -> Ran[PairRekeyHow]:
        return self._pair.rekey(link, step)

    def pair_rollback(self, link: PairLink) -> Ran[PairRollbackHow]:
        return self._pair.rollback(link)

    def pair_state(self, iface: IfName) -> PairState:
        return self._pair.state(iface)

    def pair_keys(self, iface: IfName) -> PairSecret:
        return self._pair.keys(iface)

    # ── обвязка шлюза ───────────────────────────────────────────────────────
    def gw_state(self) -> GwState:
        return self._state.state()

    def gw_env(self) -> GwEnv:
        return self._env.get()

    def gw_env_put(self, patch: GwEnv, drop: tuple[GwEnvKey, ...] = ()) -> GwEnvPut:
        return self._env.put(patch, drop)

    def gw_link_get(self, kind: ConfKind) -> Conf | None:
        return self._state.link_get(kind)

    def gw_issued(self) -> Moment | None:
        return self._state.issued()

    def gw_issued_put(self, at: Moment) -> bool:
        return self._state.issued_put(at)

    def gw_link_apply(self, conf: Conf, iface_nets: tuple[Net4, ...], extra: GwEnv | None = None) -> Ran[GwLinkHow]:
        return self._gw.link_apply(conf, iface_nets, extra)

    def gw_uplink_begin(self, conf: Conf, uplink_if: IfName, keys: UplinkKeys, wait: int) -> Ran[GwUplinkBeginHow]:
        return self._gw.uplink_begin(conf, str(uplink_if), keys, wait)

    def gw_uplink_end(self, uplink_if: IfName, commit: bool, restore: UplinkKeys | None = None) -> Ran[GwUplinkEndHow]:
        return self._gw.uplink_end(str(uplink_if), commit, restore)

    def gw_join(self, conf: Conf, channel_port: Port | None) -> Ran[GwJoinHow]:
        return self._gw.join(conf, channel_port)

    def gw_join_finish(self, channel_port: Port | None, extra: GwEnv) -> Started:
        return self._gw.join_finish(channel_port, extra)

    def gw_reassert(self) -> Ran[GwApplyHow]:
        return self._gw.reassert()

    # ── линк шлюза к резерву ────────────────────────────────────────────────
    def gw_rsv_state(self) -> RsvState:
        return self._rsv.state()

    def gw_rsv_transfer(self) -> Transfer:
        return self._rsv.transfer()

    def gw_rsv_up(self, conf: Conf, admin_ips: tuple[Addr4, ...]) -> Ran[RsvUpHow]:
        return self._rsv.up(conf, admin_ips)

    def gw_rsv_put(self, step: RsvPutStep, sources: tuple[Net4, ...] = ()) -> Ran[RsvPutHow]:
        return self._rsv.put(step, sources)

    def gw_rsv_reassert(self) -> Ran[RsvReassertHow]:
        return self._rsv.reassert()

    def gw_rsv_tg(self, on: bool) -> Ran[RsvTgHow]:
        return self._rsv.tg(on)

    # ── шаг после открытия сокета ───────────────────────────────────────────
    def sweep(self) -> None:
        self._gw.sweep()


__all__ = ["Link"]
