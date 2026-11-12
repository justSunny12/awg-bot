"""agentports_report.py — порты доклада шлюза (`agent/gw/report`) над прежним агентом.

Каждая операция зовёт прежний метод `services` по имени в момент вызова: тесты и
экраны подменяют методы на экземпляре и на подклассе (`carries_traffic`,
`cached_status`), и подмена доходит до модуля. База — `services.db` при каждом
обращении.
"""
from __future__ import annotations

from awgbot.agent.gw.report.ops import Ports


class _Svc:
    def __init__(self, services) -> None:
        self._s = services

    def keep_base_note(self) -> None:
        if hasattr(self._s, "keep_base_note"):
            self._s.keep_base_note()

    def cached_status(self, max_age_seconds: float):
        return self._s.cached_status(max_age_seconds)

    def link_ok(self, st) -> bool:
        return self._s.link_ok(st)

    def link_role(self) -> str:
        return self._s.link_role()

    def link_standby_known(self):
        return self._s.link_standby_known()


class _Host:
    def server_old(self) -> str:
        from awgbot.domain.selfupdate import SERVER_OLD
        return SERVER_OLD

    def space_ranges(self):
        from awgbot.util import lanspace
        return lanspace.SPACE_RANGES


def ports(services) -> Ports:
    return Ports(db=lambda: services.db, svc=_Svc(services), host=_Host())
