"""ops.py — исполнение операций модуля link над частями модуля: линк слота — `slot.py`, обвязка
шлюза — `gw.py` (её параметры — `gw_env.py`, итог и стоящие конфиги — `gw_state.py`)."""
from __future__ import annotations

from typing import Final

from awgbot.core.iface.model import ConfStage
from awgbot.core.job.model import Started
from awgbot.core.link.gw import GwLink
from awgbot.core.link.gw_env import GwEnvFile
from awgbot.core.link.gw_state import GwStateFiles
from awgbot.core.link.model import (Conf, ConfKind, GwApplyHow, GwEnv, GwEnvKey, GwEnvPut, GwJoinHow, GwLinkHow,
                                    GwState, GwUplinkBeginHow, GwUplinkEndHow, I1, JoinId, SlotJoinHow, SlotJoinStep,
                                    SlotLink, SlotPing, SlotPutHow, SlotPutStep, SlotRekeyHow, SlotRekeyStep,
                                    SlotResetHow, SlotRollbackHow, UplinkKeys)
from awgbot.core.link.slot import Slot
from awgbot.core.model import Ran
from awgbot.proto.types import IfName, Moment, Net4, Port


class Link:
    def __init__(self, slot: Slot, gw: GwLink, env: GwEnvFile, state: GwStateFiles) -> None:
        self._slot: Final = slot
        self._gw: Final = gw
        self._env: Final = env
        self._state: Final = state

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

    # ── обвязка шлюза ───────────────────────────────────────────────────────
    def gw_state(self) -> GwState:
        return self._state.state()

    def gw_env(self) -> GwEnv:
        return self._env.get()

    def gw_env_put(self, patch: GwEnv, drop: tuple[GwEnvKey, ...] = ()) -> GwEnvPut:
        return self._env.put(patch, drop)[0]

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

    # ── шаг после открытия сокета ───────────────────────────────────────────
    def sweep(self) -> None:
        self._gw.sweep()


__all__ = ["Link"]
