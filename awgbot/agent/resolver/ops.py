"""ops.py — исполнение договора модуля resolver: резолверы пользователей и администратора.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.resolver.admin import AdminDns
from awgbot.agent.resolver.model import Admin, Decision, Digest, Dns, Records, Users
from awgbot.agent.resolver.users import UsersDns
from awgbot.proto.types import Addr4, IfName, Net4

log = logging.getLogger("awgbot.agent.resolver")


class Resolver:
    def __init__(self, *, users: UsersDns, admin: AdminDns) -> None:
        self._users: Final = users
        self._admin: Final = admin

    # ── резолвер пользователей ───────────────────────────────────────────────

    def users(self) -> Users:
        return self._users.users()

    def dns_for(self, iface: IfName) -> Dns:
        return self._users.dns_for(iface)

    def offer_due(self) -> bool:
        return self._users.offer_due()

    def decision_put(self, value: Decision) -> None:
        self._users.decision_put(value)

    def for_moving(self) -> bool:
        return self._users.for_moving()

    def moving_start(self, iface: IfName) -> Addr4 | None:
        return self._users.moving_start(iface)

    def moving_addr(self) -> Addr4 | None:
        return self._users.moving_addr()

    def moving_promote(self, old: IfName) -> Addr4 | None:
        addr = self._users.moving_promote(old)
        if addr is None:
            return None
        # резолвер администратора отдаёт остальное резолверу пользователей — на новый адрес сразу, а не при
        # следующем старте (у устройств администратора иначе нет DNS); его отказ финал не отменяет
        try:
            self._admin.ensure()
        except Exception as e:                              # noqa: BLE001
            log.warning("финал переезда: резолвер администратора не подтянут: %s", e)
        return addr

    def moving_cancel(self) -> None:
        self._users.moving_cancel()

    # ── резолвер администратора ──────────────────────────────────────────────

    def admin(self) -> Admin:
        return self._admin.admin()

    def admin_addr(self) -> Addr4:
        return self._admin.addr()

    def admin_ensure(self) -> bool:
        return self._admin.ensure()

    def admin_records_put(self, records: Records, nets: list[Net4], digest: Digest) -> bool:
        return self._admin.records_put(list(records), nets, digest)

    def intercept_refresh(self) -> bool:
        return self._admin.intercept_refresh()


__all__ = ["Resolver"]
