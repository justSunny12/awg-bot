"""agentports_upd.py — порты команды обновления шлюза (`agent/gw/upd`) над прежним агентом.

Выпуски, метки сторожа и поколение AmneziaWG — функциями прежних фасадов в момент
вызова (тесты подменяют `github.list_releases`, `marks.*`, `awglock.generation`);
установка ступени, условие по версии сервера и смена ключей — прежними методами
`services` по имени в момент вызова (подклассы тестов подменяют `apply_update`).
Метка процесса — атрибут прежнего модуля `upd` (её подменяют тесты); итог
«агент обновлён» строит прежний слой — со словами и событием прежних мест.
"""
from __future__ import annotations

from awgbot.agent.gw.upd.ops import Ports
from awgbot.common import config


class _Svc:
    def __init__(self, services) -> None:
        self._s = services

    def rekey_state(self) -> dict:
        return self._s.rekey_state() if callable(getattr(self._s, "rekey_state", None)) else {}

    def server_version(self) -> str:
        return self._s.server_version()

    def update_gate(self, server_version: str):
        from awgbot.domain.selfupdate import UpdatePeer
        return self._s._update_gate([UpdatePeer(slot=0, name="", version=server_version, fresh=True)])

    def apply_update(self, step, *, hold: str) -> None:
        self._s.apply_update(step, hold=hold)


class _Host:
    @property
    def update_error(self) -> type[Exception]:
        from awgbot.agent.updates.github.release import UpdateError
        return UpdateError

    def installed(self) -> str:
        return config.INSTALLED_VERSION

    def parse_version(self, ver: str):
        from awgbot.agent.updates.github.release import parse_version
        return parse_version(ver)

    def list_releases(self):
        from awgbot.domain.releases import github
        return github.list_releases()

    def is_release_build(self, inst, releases) -> bool:
        from awgbot.agent.updates.github import pick
        return pick._is_release_build(inst, releases)

    def pick_target(self, inst, releases, peer=None):
        from awgbot.agent.updates.github import pick
        if peer is None:
            return pick.pick_target(inst, releases, "gateway")
        return pick.pick_target(inst, releases, "gateway", None, peer)

    def awg_generation(self):
        from awgbot.infra import awglock
        return awglock.generation()

    def commit(self) -> None:
        from awgbot.domain import updinstall
        updinstall.commit()

    def revert(self) -> None:
        from awgbot.domain import updinstall
        updinstall.revert()

    def guard_armed(self) -> bool:
        from awgbot.domain.selfupdate import marks
        return marks.guard_armed()

    def install_busy(self) -> bool:
        from awgbot.domain.selfupdate import marks
        return marks.install_busy()

    def pop_rolled_mark(self):
        from awgbot.domain.selfupdate import marks
        return marks.pop_rolled_mark()

    def revert_check(self) -> int:
        from awgbot.domain.selfupdate import marks
        return marks.revert_check()

    def proc(self) -> str:
        from awgbot.domain.gateway import upd
        return upd._PROC

    def agent_silent(self) -> str:
        from awgbot.domain.notices.fleet import agent_silent
        return agent_silent()

    def default_note(self):
        from awgbot.domain.selfupdate.core import DEFAULT_NOTE
        return DEFAULT_NOTE

    def updated_note(self, pending: str):
        from awgbot.domain.notices.fleet import agent_updated
        from awgbot.domain.selfupdate import _notification
        from awgbot.proto import events as ev
        return _notification(config.ADMIN_ID, agent_updated(pending), silent=True, kind=ev.evt_gateway_updated)


def ports(services) -> Ports:
    return Ports(db=lambda: services.db, svc=_Svc(services), host=_Host())
