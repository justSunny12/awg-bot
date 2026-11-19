"""compat.py — совместимость сторон пары (`Compat`): стороны глазами матрицы, направления, нехватка зоны, что
выключит смена выпуска.

Своя сторона собирается из чтений соседей на каждый вызов; нехватка гостевой зоны — не чаще `ZONE_CACHE_S`: план
зоны — вызов скрипта у службы хоста, а память читается вместе с ним, чтобы причина не мигала на каждом `st` у
порога памяти. Под конкретный размер базы второй стороны пересчитывается только сравнение с запомненной памятью.
Зону своей стороны спрашивают, только когда «Готов быть резервом» включено: иначе направление и так не готово.
"""
from __future__ import annotations

import threading
from typing import Callable, Final

from awgbot.agent.configs.api import Api as ConfigsApi
from awgbot.agent.health.api import Api as HealthApi
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration.api import Api as MigrationApi
from awgbot.agent.peers.api import Api as PeersApi
from awgbot.agent.reserve.model import READY, AfterVersion, PeerName, Version
from awgbot.agent.reserve.pair.compat import rules
from awgbot.agent.reserve.pair.compat.model import ZONE_CACHE_S, Side
from awgbot.agent.reserve.res.model import Direction, Whose
from awgbot.agent.reserve.zone.api import Zone
from awgbot.agent.reserve.zone.model import Shortage
from awgbot.agent.slots.api import Api as SlotsApi
from awgbot.agent.wire.pair.st import St
from awgbot.core.zone.model import guest_need_mb
from awgbot.proto.release import LINE, VERSION
from awgbot.proto.types import Bytes, Port

_MB: Final = 1 << 20
_PORTS_MAX: Final = 4


class Compat:
    def __init__(self, settings: Conf, zone: Zone, health: HealthApi, slots: SlotsApi, configs: ConfigsApi,
                 peers: PeersApi, migration: MigrationApi, monotonic: Callable[[], float]) -> None:
        self._settings: Final = settings
        self._zone: Final = zone
        self._health: Final = health
        self._slots: Final = slots
        self._configs: Final = configs
        self._peers: Final = peers
        self._migration: Final = migration
        self._mono: Final = monotonic
        self._lock: Final = threading.Lock()
        # (когда прочитано по монотонным часам, нехватка плана зоны, доступная память МБ)
        self._cache: tuple[float, Shortage | None, int | None] | None = None

    # ── стороны ──────────────────────────────────────────────────────────────
    def _awg_gen(self) -> int:
        """Поколение AmneziaWG, которое несёт поставка (по нему судит матрица); не узнать — 0."""
        try:
            return max(0, min(255, int(self._migration.generation().target)))
        except HostRefused:
            return 0

    def _ports(self) -> tuple[Port, ...]:
        """Порты AWG пользователей: основного интерфейса (из настройки установки и из конфига, если разошлись) и
        интерфейса окна переезда профилей, пока он заведён; без повторов, не больше четырёх."""
        got: list[Port] = []
        for iface in self._peers.ifaces():
            for p in ((iface.declared, iface.port) if iface.role == "main" else (iface.port,)):
                if p is not None and int(p) and Port(int(p)) not in got:
                    got.append(Port(int(p)))
        return tuple(got[:_PORTS_MAX])

    def mine(self, db_bytes: Bytes | None = Bytes(0)) -> Side:
        ready = bool(self._settings.get(READY))
        return Side(me=True, name=PeerName(str(self._configs.server_name())), version=VERSION, line=LINE,
                    ready=ready, gw=any(s.usable for s in self._slots.list()), gen=self._awg_gen(),
                    ports=self._ports(), zone=self.zone_lack(db_bytes) if ready else None)

    def peer(self, st: St | None, version: Version, line: Version) -> Side:
        if st is None:
            return Side(me=False, name=PeerName(""), version=version, line=line, ready=False, gw=False, gen=0,
                        ports=())
        zone = None
        if st.zone is not None:
            zone = Shortage(why=st.zone, need_mb=max(0, int(st.zone_need or 0)),
                            free_mb=max(0, int(st.zone_free or 0)))
        return Side(me=False, name=PeerName(st.name), version=version, line=line, ready=bool(st.ready),
                    gw=bool(st.gw), gen=max(0, min(255, int(st.gen))),
                    ports=tuple(Port(int(p)) for p in st.ports if int(p))[:_PORTS_MAX], zone=zone)

    # ── матрица ──────────────────────────────────────────────────────────────
    def direction(self, src: Side, dst: Side, pkg_fresh: bool = True) -> Direction:
        return rules.direction(src, dst, pkg_fresh)

    def release(self, peer_line: Version) -> tuple[Version, Whose] | None:
        return rules.release(LINE, peer_line)

    def zone_lack(self, db_bytes: Bytes | None) -> Shortage | None:
        plan, free = self._zone_read()
        if plan is not None:
            return plan
        if db_bytes is None:
            return None                      # здесь уже гость второй стороны: его память занята
        need = guest_need_mb(int(db_bytes))
        if free is None or free >= need:
            return None                      # не узнать — не «не хватает»
        return Shortage(why="memory", need_mb=need, free_mb=free)

    def _zone_read(self) -> tuple[Shortage | None, int | None]:
        with self._lock:
            now = self._mono()
            if self._cache is not None and now - self._cache[0] < ZONE_CACHE_S:
                return self._cache[1], self._cache[2]
            try:
                plan = self._zone.lack(Bytes(0))
            except HostRefused:
                plan = Shortage(why="plan")
            if plan is not None and plan.why == "memory":
                plan = None                  # память — своим сравнением под размер базы второй стороны
            try:
                got = self._health.memory()
            except HostRefused:
                got = None
            free = None if got is None else int(got) // _MB
            self._cache = (now, plan, free)
            return plan, free

    # ── что изменит смена выпуска ────────────────────────────────────────────
    def after(self, peer: Side | None, version: Version, line: Version) -> AfterVersion | None:
        return rules.after(peer, version, line, here_version=VERSION, here_line=LINE)


__all__ = ["Compat"]
