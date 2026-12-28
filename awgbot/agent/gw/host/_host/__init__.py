"""_host — сторона хоста модуля gw.host: обвязка шлюза, маршруты и интерфейсы у службы хоста.

Три протокола по сторонам службы хоста; потребитель берёт только те, что зовёт, — их можно подменить по одному:
- `Rig` — обвязка: скрипт обвязки, её юнит и таблицу `awg_gw_guard` агент не трогает сам; линк, аплинк,
  сопряжение и полная обвязка — операции `link.gw_*` (режим скрипта, окружение и строки итога — закрытое службы
  хоста), состояние юнита обвязки — `unit.state`;
- `Routes` — таблица и чужая цепочка FORWARD — `fw.gw_table`, `fw.gw_forward`, политика «метка → аплинк»,
  маршрут по умолчанию и подсети его интерфейса (`link_routes`, `link_routes6`) — `route.*`;
- `Ifaces` — интерфейсы AWG со слов ядра — `iface.*`.

Конфиги идут строками `core.link.model.Conf`, исходы исполнителя — `Ran[H]`; вывод скриптов агент не разбирает.
Отказ службы хоста — `kernel.host.HostRefused` как есть. Исполнение всех трёх — один `core.Core` над клиентом
службы хоста; сборка раздаёт его потребителям под нужными протоколами.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.core.fw.model import Forward, GwTable
from awgbot.core.iface.model import Handshake, Params, PeerSeen, PeerState
from awgbot.core.job.model import JobHow
from awgbot.core.link.model import (Conf, ConfKind, GwApplyHow, GwEnv, GwEnvKey, GwEnvPut, GwJoinHow, GwLinkHow,
                                    GwState, GwUplinkBeginHow, GwUplinkEndHow, UplinkKeys)
from awgbot.core.model import Ran
from awgbot.core.route.model import DefaultRoute, GwPolicy
from awgbot.core.unit.model import UnitState
from awgbot.proto.types import IfAddr4, IfName, Moment, Net4, Port


class Rig(Protocol):
    # ── обвязка: юнит, итог прогона, метка выпуска ───────────────────────────
    def gw_state(self) -> GwState: ...

    def gw_env(self) -> GwEnv: ...

    def gw_env_put(self, patch: GwEnv, drop: tuple[GwEnvKey, ...]) -> GwEnvPut: ...

    def gw_issued(self) -> Moment | None: ...

    def gw_issued_put(self, at: Moment) -> bool: ...

    def unit_state(self) -> UnitState:
        """Юнит обвязки (`awg-link-gw.service`) со слов systemd; не ответил — поля пусты."""
        ...

    def gw_reassert(self) -> Ran[GwApplyHow]: ...

    # ── линк, аплинк, сопряжение ─────────────────────────────────────────────
    def gw_link_get(self, kind: ConfKind) -> Conf | None: ...

    def gw_link_apply(self, conf: Conf, iface_nets: tuple[Net4, ...], extra: GwEnv | None) -> Ran[GwLinkHow]: ...

    def gw_uplink_begin(self, conf: Conf, uplink_if: str, keys: UplinkKeys, wait: int) -> Ran[GwUplinkBeginHow]: ...

    def gw_uplink_end(self, uplink_if: str, commit: bool, restore: UplinkKeys | None) -> Ran[GwUplinkEndHow]: ...

    def gw_join(self, conf: Conf, channel_port: Port | None) -> Ran[GwJoinHow]: ...

    def gw_join_finish(self, channel_port: Port | None, extra: GwEnv, limit_s: int) -> Ran[JobHow]:
        """Полная обвязка после сопряжения заданием и ожидание его итога до `limit_s`; срок вышел —
        `HostRefused(timeout)` (исход неизвестен)."""
        ...


class Routes(Protocol):
    # ── таблица, маршруты ────────────────────────────────────────────────────
    def gw_table(self) -> GwTable: ...

    def gw_forward(self) -> Forward: ...

    def default_route(self) -> DefaultRoute: ...

    def link_routes(self, dev: str) -> tuple[Net4, ...]: ...

    def link_routes6(self, dev: str) -> tuple[str, ...]: ...

    def gw_policy(self, table: int, mark: int, uplink: str) -> GwPolicy: ...

    def gw_policy_put(self, table: int, mark: int, uplink: str) -> GwPolicy: ...


class Ifaces(Protocol):
    # ── интерфейсы AWG со слов ядра ──────────────────────────────────────────
    def names(self) -> tuple[IfName, ...]: ...

    def show(self, iface: str) -> tuple[PeerState, ...]: ...

    def handshake(self, iface: str) -> Handshake: ...

    def handshakes(self) -> tuple[PeerSeen, ...]: ...

    def params(self, iface: str) -> Params: ...

    def live_addrs(self, iface: str) -> tuple[IfAddr4, ...]: ...

    def restart(self, iface: str) -> None: ...

    def peer_endpoint_live(self, iface: str, pub: str, endpoint: str) -> None: ...

    def rebind(self, iface: str) -> bool: ...


__all__ = ["Ifaces", "Rig", "Routes"]
