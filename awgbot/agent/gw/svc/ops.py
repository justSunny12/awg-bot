"""ops.py — исполнение договора gw.svc: SMB в туннеле по последнему такту, обзор своей сети, шаг такта монитора.

Шаг такта при открытой сессии: отложенные записи соседей (помощник появился) — применить и ответить серверу тем же
отпечатком; поломку на шлюзе починили и канал говорит, что пора (`gw.channel.retry_due("peer_svc")`), — просьба
прислать записи снова: свой список серверу заново словом `svc`, по нему сервер повторит записи соседей, если прошлый
ответ был отказом. Состояние (`state`) — по последнему такту: обзора (`scan`) или монитора (`observe`).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.host.model import Probe
from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.svc import peers, scan, status
from awgbot.agent.gw.svc.ctx import Ctx
from awgbot.agent.gw.svc.model import Smb
from awgbot.agent.gw.svc.store import SEEN
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.svc")


class Services:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def state(self) -> Smb | None:
        return status.smb_of(self._ctx.store.obj(SEEN))

    def scan(self) -> bool:
        c = self._ctx
        changed = scan.scan(c)
        if changed and self._online():
            scan.push(c)
        try:
            status.remember(c, status.smb_now(c, c.gwhost.env()))   # состояние — по последнему такту обзора
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: строки юнита обвязки не прочитаны — состояние SMB прежнее: %s", e)
        return changed

    def observe(self, probe: Probe) -> tuple[Smb | None, tuple[Check, ...]]:
        c = self._ctx
        if self._online():
            got = peers.retry(c, probe.env)
            if got is not None:
                peers.answer(c, got)
            else:
                try:
                    due = c.channel.retry_due("peer_svc")
                except ApiError:
                    due = False
                if due:
                    scan.push(c)
        smb, checks = status.status(c, probe.env)
        if smb is not None:
            status.remember(c, smb)
        return smb, checks

    def _online(self) -> bool:
        try:
            return bool(self._ctx.channel.state().online)
        except ApiError as e:
            log.warning("шлюз: состояние канала не прочитано: %s", e)
            return False


__all__ = ["Services"]
