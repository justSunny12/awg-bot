"""Модель хоста шлюза для стенда экранов: состояние хоста и ответы службы хоста функциями над ним.

Мир стенда — состояние, а не порядок вызовов: агент шлюза спрашивает службу хоста сколько хочет и в каком хочет
порядке. Сейчас модель отвечает загрузкой хоста, а все чтения такта монитора (обход обвязки, линк, таблица,
маршрут по умолчанию, замер, слово питания, ядра, модуль AWG, владелец sshd, файл фильтра) — отказом службы хоста:
агент видит «не узнать», панель — строки этого случая. Ответы по существу для каждого чтения добавляет первый
сценарий, которому нужно узнанное значение; операция, которой нет ни в ответах, ни в отказах, — `Unprogrammed`
(провал с её именем), а не выдуманный ответ.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.host.model import Boot, BootId
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Moment
from tests5.kit.host import FakeHost

HOST = "pi"                                    # имя хоста эталонов 4.2.0

# чтения такта монитора и SSH-доступа, на которые модель пока отвечает отказом службы хоста («не узнать»)
UNREAD: tuple[str, ...] = (
    "link.gw_state", "link.gw_env", "link.gw_link_get", "unit.state", "fw.gw_table", "fw.gw_forward", "fw.gw_local",
    "route.default_route", "iface.show", "iface.names", "host.metrics", "host.throttled", "host.kernels",
    "host.awg_module", "host.sshd_owner",
)


@dataclass
class GatewayHost:
    """Состояние хоста шлюза: загрузка (идентификатор и момент)."""
    moment: Callable[[], str] | None = None     # часы мира строкой хранения
    boot_id: str = "boot-1"
    boot_at: str | None = None                  # не задан — момент первого вопроса (старт роли)

    def fake(self) -> FakeHost:
        host = FakeHost()
        host.answer_with("host.boot", self.boot)
        for op in UNREAD:
            host.answer_with(op, _refuse(op))
        return host

    def boot(self) -> Boot:
        if self.boot_at is None:
            assert self.moment is not None, "модель хоста без часов мира: настоящих часов у стенда нет"
            self.boot_at = self.moment()
        return Boot(id=BootId(self.boot_id), at=Moment(self.boot_at))


def _refuse(op: str) -> Callable[..., Any]:
    def answer(*_: Any, **__: Any) -> Any:
        raise HostRefused(HostRefusal(op=op, code="failed", why="", detail="", path=""))
    return answer


__all__ = ["GatewayHost", "HOST", "UNREAD"]
