"""window.py — интерфейс окна переезда: заведение, финал (он становится основным), снятие.

Заводит интерфейс служба хоста заданием (до `iface.model.DEFINE_S`): конфиг с ключами и обфускацией,
юнит включён и поднят; строка `peer_iface` пишется этой же операцией. На финале модуль пишет свои
настройки основного интерфейса (имя, подсеть, порт — из его конфига; читаются на старте, поэтому
действуют после перезапуска службы, его назначает `migration`), а до перезапуска роли меняются
строками: новый — `main`, прежний основной — `moving`, чтобы его можно было погасить. На старте
процесса строки `main` снимаются: основной снова называет настройка.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.lanes import Lanes, no_iface
from awgbot.agent.peers.model import (AWG_INTERFACE, DOWN, MAIN, SCRIPT, SERVER_PORT, SUBNET_CIDR, SUBNET_PREFIX,
                                      Defined, SubnetPrefix)
from awgbot.agent.peers.store import Store
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.proto.types import IfName, Port

log = logging.getLogger("awgbot.agent.peers")

def _main_refused(iface: str) -> ApiError:
    return ApiError("failed", {"why": MAIN, "iface": iface})


class Window:
    def __init__(self, *, store: Store, lanes: Lanes, host: Host, conf: Conf, clock: Clock) -> None:
        self._store: Final = store
        self._lanes: Final = lanes
        self._host: Final = host
        self._conf: Final = conf
        self._clock: Final = clock

    def define(self, iface: IfName, subnet_prefix: SubnetPrefix, port: Port | None) -> Defined:
        if iface == self._lanes.main().name:
            raise _main_refused(iface)
        ran, made = self._host.define(iface, subnet_prefix, port)
        if ran.end != "ok" or made is None:
            raise ApiError("failed", {"why": SCRIPT, "end": ran.end, "ran_why": ran.why or "", "detail": ran.text})
        if not made.created:
            self._up(iface)
        with self._store.tx():
            self._store.row_put(iface, "moving", str(subnet_prefix), self._clock.moment())
        self._lanes.forget(iface)
        lane = self._lanes.lane(iface)
        # порт — итог задания: скрипт без порта приёма задание не кончает, а чтение параметров может не удаться,
        # и окно, поднятое на хосте, осталось бы без порта
        return Defined(iface=replace(self._lanes.iface(lane), port=made.port), created=bool(made.created),
                       port=Port(int(made.port)))

    def _up(self, iface: IfName) -> None:
        """Строка интерфейса пишется только поднятому интерфейсу. Конфиг уже был — скрипт в этой ветке юнит не
        поднимает (выходит раньше), и оборванный между конфигом и `enable --now` подъём стал бы окном без
        интерфейса. Поднят — значит активен: включённость влияет только на подъём после перезагрузки, а незнакомое
        слово о ней служба хоста отдаёт пустым, и погасить по нему живое окно нельзя. Слово systemd — данными
        отказа; systemd о юните молчит — отказ службы хоста."""
        st = self._host.iface_state(iface)
        if not st.active:
            raise HostRefused(HostRefusal(op="unit.iface_state", code="unavailable"))
        if st.active != "active":
            raise ApiError("failed", {"why": DOWN, "active": st.active})

    def promote(self, iface: IfName) -> None:
        lane = next((x for x in self._lanes.lanes() if x.name == iface and x.role == "moving"), None)
        if lane is None:
            raise no_iface(iface)
        # порт — из конфига нового интерфейса: не прочитан — отказ службы хоста, ничего не записано
        got = self._host.params(iface)
        port = int(got.port or self._lanes.declared() or 0)
        old = self._lanes.main()
        self._conf.put(AWG_INTERFACE, str(iface))
        self._conf.put(SUBNET_PREFIX, lane.prefix)
        self._conf.put(SUBNET_CIDR, f"{lane.prefix}.0/24")
        self._conf.put(SERVER_PORT, port)
        at = self._clock.moment()
        with self._store.tx():
            self._store.row_put(iface, "main", lane.prefix, at)
            if old.name != iface:
                self._store.row_put(old.name, "moving", old.prefix, at)
        self._lanes.forget(iface)
        self._lanes.forget(old.name)
        log.info("переезд: основным интерфейсом станет %s (после перезапуска службы)", iface)

    def retire(self, iface: IfName) -> bool:
        if iface == self._lanes.main().name:
            raise _main_refused(iface)
        try:
            was = self._host.retire(iface)
        finally:
            self._lanes.forget(iface)
        with self._store.snapshot():
            known = any(r.name == iface for r in self._store.rows())
        if known:
            with self._store.tx():
                self._store.row_drop(iface)
        return was

    def settle(self) -> None:
        """Шаг старта: строки `main` прежнего процесса отслужили — основной называет настройка."""
        with self._store.snapshot():
            stale = any(r.role == "main" for r in self._store.rows())
        if stale:
            with self._store.tx():
                self._store.mains_drop()


__all__ = ["Window"]
