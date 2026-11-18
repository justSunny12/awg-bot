"""guest.py — сборка службы хоста для зоны: те же договоры в процессе гостевого экземпляра.

Гостевой экземпляр (резерв: агент второй стороны в гостевой зоне) к службе хоста сервера
не ходит: он несёт чужие данные и токен, и канал из зоны к процессу root ослабил бы
изоляцию зоны. Свои команды над своей зоной он исполняет сам — этой сборкой: те же
`Api` модулей `iface`, `fw`, `route`, `host`, исполняемые в его процессе над исполнителем
программ зоны (закрытый перечень программ, две сетевые привилегии, не root). Стороны
хоста модулей агента у гостя те же, что у сервера: подменяется служба хоста, а не
стороны (`agent/kernel/host::HostClient.local(build(…))`).

Чем сборка отличается от службы хоста сервера:
- сокета, классов клиентов и заданий нет: операции зовутся в процессе, ответ — то же
  значение или тот же `ApiError`, что по сокету;
- операция вне перечня `GUEST_OPS` и модули вне сборки (`link`, `zone`, `dns`, `lan`,
  `unit`, `net`, `job`, `update`, `files`) — `denied{why: class}`;
- принятые образы (`fw.drop`, `route.*`) держатся в памяти процесса гостя (`state=None`)
  либо в каталоге зоны, который пишет гость (`state`);
- директивы awg-quick срезаются кодом (тот же срез, что на хосте: `core/iface/strip.py`),
  программы `awg-quick` в зоне нет;
- резолвер зоны после `route.domains_put` перезапускает не служба хоста, а юнит
  наблюдения за файлом списков (`dns_reload="watch"`): запись ждёт отметку применённого
  в каталоге состояния зоны (`dns_applied`), не дождалась за срок — тот же отказ
  `failed{why: restart}`;
- сроки — в том же множителе, что у службы хоста сервера (`scale`): гость собирается с
  множителем своего процесса.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, Mapping, NoReturn, Protocol, Sequence, cast

from awgbot.core.fw import api as fw_api
from awgbot.core.host import api as host_api
from awgbot.core.iface import api as iface_api
from awgbot.core.route import api as route_api
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of

# операции, которые сборка для зоны исполняет; прочие операции тех же `Api` — `denied{why: class}`
GUEST_OPS: Final[Mapping[str, frozenset[str]]] = {
    "iface": frozenset({"show", "params", "conf_peers", "allowed", "addrs", "heads", "psk", "live_addrs",
                        "peer_put", "peer_del", "rebuild", "peer_allowed_live", "addr_put", "addr_del", "conf_wait"}),
    "fw": frozenset({"drop_put", "drop_get", "drop_live", "acct_get", "acct_put"}),
    "route": frozenset({"dst_ensure", "src_put", "set_del", "rules_put", "hooks_put", "clamp_add", "domains_put",
                        "rule_put", "active_put", "slot_put", "slot_drop", "rfpeer_put", "lanmap_put",
                        "lanmap_present", "probe", "ping", "facts", "policy_state", "state", "members"}),
    "host": frozenset({"boot", "metrics"}),
}

DnsReload = Literal["unit", "watch"]     # перезапуск резолвера: юнитом systemd (хост) / наблюдением за файлом (зона)


@dataclass(frozen=True)
class RunDone:
    """Итог программы в зоне: код возврата и её вывод."""
    code: int
    out: bytes
    err: bytes


class ZoneRunner(Protocol):
    """Исполнитель программ в зоне — закрытый перечень программ и их аргументов, не root.
    Реализация — у агента (`agent/reserve/guest/zonexec.py`): перечень программ — его.
    Программа вне перечня — `PermissionError`; не уложилась в срок — `TimeoutError`."""

    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None) -> RunDone: ...


@dataclass(frozen=True)
class GuestHost:
    """Служба хоста гостя: исполнители договоров модулей в его процессе. Методы вне
    `GUEST_OPS` отвечают `denied{why: class}`."""
    iface: iface_api.Api
    fw: fw_api.Api
    route: route_api.Api
    host: host_api.Api


def build(runner: ZoneRunner, *, conf_dir: str, state: Path | None, dnsmasq_conf: str, dns_applied: str,
          dns_reload: DnsReload = "watch", scale: float = 1.0) -> GuestHost:
    """Собрать службу хоста для зоны над исполнителем `runner`: `conf_dir` — каталог
    конфигов клонов в хранилище гостя; `state` — каталог принятых образов (`None` — в
    памяти процесса); `dnsmasq_conf` — файл списков резолвера зоны; `dns_applied` — каталог
    состояния зоны, куда юнит перезапуска резолвера кладёт отметку применённых списков (гостю
    — только на чтение); `dns_reload` — как применяются списки; `scale` — множитель сроков
    процесса (0 < `scale` ≤ 1; меньше 1 — стенды и тесты). Зовёт только сборка гостевого
    экземпляра (`agent/main.py`)."""
    if not 0 < scale <= 1:
        raise ValueError("множитель сроков — больше 0 и не больше 1")
    # сборка модулей живёт в `core/server.py`, а её общий слой (`core/os/base.py`) берёт отсюда
    # `DnsReload` и `ZoneRunner`: импорт при вызове, чтобы договор грузился без тел модулей
    from awgbot.core import server
    from awgbot.core.desired import Desired
    from awgbot.core.os.applylock import ApplyLock
    from awgbot.core.os.base import Base, Paths
    from awgbot.core.os.jobs import Jobs
    from awgbot.core.os.zonehost import ZoneHost

    desired = Desired(state)                     # каталог образов — сам `state`, как назван выше
    desired.open()
    paths = Paths(state=state, scripts=None, awg_dir=conf_dir, dnsmasq_conf=dnsmasq_conf, dns_reload=dns_reload,
                  dns_applied=dns_applied, agent_data=str(state) if state is not None else "/")
    built = server.zone(Base(ZoneHost(runner), Jobs.none(), desired, ApplyLock(), paths, zone=True, scale=scale))
    return GuestHost(iface=cast(iface_api.Api, _Only(built["iface"].impl, built["iface"].api, "iface")),
                     fw=cast(fw_api.Api, _Only(built["fw"].impl, built["fw"].api, "fw")),
                     route=cast(route_api.Api, _Only(built["route"].impl, built["route"].api, "route")),
                     host=cast(host_api.Api, _Only(built["host"].impl, built["host"].api, "host")))


class _Only:
    """Исполнитель модуля в сборке зоны: операции из `GUEST_OPS` — как есть, прочие
    операции договора — `denied{why: class}`, как у клиента, которому класс их не открыл."""

    def __init__(self, impl: object, api: type, module: str) -> None:
        self._impl = impl
        self._closed = frozenset(ops_of(api, module)) - GUEST_OPS[module]

    def __getattr__(self, name: str) -> object:
        if name in self._closed:
            return _denied
        return getattr(self._impl, name)


def _denied(*_args: object, **_kwargs: object) -> NoReturn:
    raise ApiError("denied", {"why": "class"})


__all__ = ["GUEST_OPS", "DnsReload", "RunDone", "ZoneRunner", "GuestHost", "build"]
