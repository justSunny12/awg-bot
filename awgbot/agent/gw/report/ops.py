"""ops.py — доклад шлюза серверу и то, что шлюз знает о сервере из `role`.

Тела — функциями в `_body`; здесь — исполнитель с прежними именами для
прежнего слоя (ответы — прежние значения). Записи — те же ключи прежней базы.
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.gw.report import _body
from awgbot.agent.gw.report._ports import Host, Ports, Svc
from awgbot.agent.kernel.clock import Clock

__all__ = ["Host", "Ports", "Report", "Svc"]


class Report:
    def __init__(self, *, clock: Clock, ports: Ports) -> None:
        self.clock: Final = clock
        self.p: Final = ports

    def first_start_note(self, fresh_db: bool) -> None:
        _body.first_start_note(self, fresh_db)

    def installed_report_pending(self) -> bool:
        return _body.installed_report_pending(self)

    def installed_report_done(self) -> None:
        _body.installed_report_done(self)

    def set_link_role(self, active: bool, standby: Any = None, name: Any = None, caps: Any = None,
                      server: Any = ..., lan_virtual: Any = ..., bot: Any = ...) -> None:
        _body.set_link_role(self, active, standby, name, caps, server, lan_virtual, bot)

    def link_role(self) -> str:
        return _body.link_role(self)

    def link_standby_known(self) -> bool | None:
        return _body.link_standby_known(self)

    def link_server_bot(self) -> dict[str, str]:
        return _body.link_server_bot(self)

    def link_server_caps(self) -> list[str]:
        return _body.link_server_caps(self)

    def server_version(self) -> str:
        return _body.server_version(self)

    def lan_virtual(self) -> list[str]:
        return _body.lan_virtual(self)

    def link_slot_name(self) -> str:
        return _body.link_slot_name(self)

    def carries_traffic(self) -> bool:
        return _body.carries_traffic(self)

    def rf_note(self, text: str) -> str:
        return _body.rf_note(self, text)
