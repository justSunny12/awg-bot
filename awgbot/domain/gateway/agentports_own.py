"""
agentports_own.py — порты своих списков шлюза (`agent/gw/own`) над прежним слоем.

Общие — из `agentports_host.py`. Метка запуска — атрибут класса сервисов
`_own_run` (тесты ставят её на классе; новый экземпляр того же процесса
продолжает нумерацию правок); склонение числа — `util/textfmt.plural_ru`.
"""
from __future__ import annotations

from awgbot.domain.gateway import agentports_host as hostports


class Run:
    def __init__(self, services) -> None:
        self._s = services

    def get(self):
        return self._s._own_run

    def set(self, run):
        type(self._s)._own_run = run


def plural(n, one, few, many):
    from awgbot.util.textfmt import plural_ru
    return plural_ru(n, one, few, many)


def ports(services):
    from awgbot.agent.gw.own.ops import Ports
    return Ports(hooks=services, db=hostports.db(services), mem=hostports.Memory(services), guard=hostports.Guard(),
                 files=hostports.Files(), kinds=hostports.Kinds(), times=hostports.times(), run=Run(services),
                 plural=plural)
