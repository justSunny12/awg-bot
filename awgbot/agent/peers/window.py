"""window.py — интерфейс окна переезда: заведение, финал (он становится основным), снятие.

Заводит интерфейс служба хоста заданием (до `iface.model.DEFINE_S`): конфиг с ключами и обфускацией,
юнит включён и поднят; строка `peer_iface` пишется этой же операцией.

Финал — одной транзакцией базы: строка нового — `main`, строка прежнего основного — `old` (окном переезда он
не считается, гасит его `migration`), и записи устройств меняют имя интерфейса (`devices.iface_promoted`):
пустое имя у записи всегда значит «основной». Настройки основного интерфейса пишутся после коммита — подсеть,
порт (из его конфига), имя последним: правда уже в базе, а оборванную запись допишет шаг старта. Имя — последним,
потому что по нему старт узнаёт, догнали ли настройки строку `main`.

Шаг старта (`settle`): настройка имени равна строке `main` — строка отслужила и снимается; не равна —
настройки дописываются, строка остаётся (этот процесс живёт по ней, снимет её следующий старт).
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Final

from awgbot.agent.devices import api as devices_api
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

# отказ `iface.retire` «конфига интерфейса в каталоге нет»; прочие `invalid` (имя линка и т. п.) — отказ
_NO_CONF: Final = ("invalid", "unknown")


def _main_refused(iface: str) -> ApiError:
    return ApiError("failed", {"why": MAIN, "iface": iface})


class Window:
    def __init__(self, *, store: Store, lanes: Lanes, host: Host, conf: Conf, clock: Clock,
                 devices: devices_api.Api) -> None:
        self._store: Final = store
        self._lanes: Final = lanes
        self._host: Final = host
        self._conf: Final = conf
        self._clock: Final = clock
        self._devices: Final = devices

    def define(self, iface: IfName, subnet_prefix: SubnetPrefix, port: Port | None) -> Defined:
        if iface == self._lanes.main().name:
            raise _main_refused(iface)
        # строка прежнего основного стоит и после гашения (конфиг ушёл в `.conf.old`, каталог имени не называет):
        # заведение окна с тем же именем перезаписало бы её ролью окна, и уборка прежнего потеряла бы его навсегда
        with self._store.snapshot():
            if any(r.name == iface and r.role == "old" for r in self._store.rows()):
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
        at = self._clock.moment()
        with self._store.tx():
            self._store.row_put(iface, "main", lane.prefix, at)
            if old.name != iface:
                self._store.row_put(old.name, "old", old.prefix, at)
                # вложенная рамка того же коммита: роли интерфейсов и имена у записей не расходятся ни при каком
                # обрыве — запись с пустым именем стоит на том, что строка называет основным
                self._devices.iface_promoted(old.name, iface)
        self._lanes.forget(iface)
        self._lanes.forget(old.name)
        if not self._settings(iface, lane.prefix, port):
            log.warning("переезд: настройки основного интерфейса %s не записаны, допишет старт", iface)
        log.info("переезд: основной интерфейс — %s", iface)

    def _settings(self, iface: IfName, prefix: str, port: int) -> bool:
        """Настройки основного: подсеть, порт, затем имя. Отказ записи — строка журнала (её зовущий говорит, кто
        допишет), а не отказ операции: правда уже в базе."""
        try:
            self._put_settings(iface, prefix, port)
        except OSError as e:
            log.warning("настройки основного интерфейса %s: запись не удалась: %s", iface, e)
            return False
        return True

    def _put_settings(self, iface: IfName, prefix: str, port: int) -> None:
        self._conf.put(SUBNET_PREFIX, prefix)
        self._conf.put(SUBNET_CIDR, f"{prefix}.0/24")
        self._conf.put(SERVER_PORT, port)
        self._conf.put(AWG_INTERFACE, str(iface))

    def main_settle(self) -> bool:
        """Настройки основного догнали строку `main`; не догнали — дописать, строку не снимая. Отказ записи —
        `False` и отладочная строка: о серии отказов говорит зовущий, один раз."""
        with self._store.snapshot():
            row = next((r for r in self._store.rows() if r.role == "main"), None)
        if row is None or str(self._conf.get(AWG_INTERFACE)) == row.name:
            return True
        got = self._host.params(IfName(row.name))
        try:
            self._put_settings(IfName(row.name), row.prefix, int(got.port or self._lanes.declared() or 0))
        except OSError as e:
            log.debug("настройки основного интерфейса %s: запись не удалась: %s", row.name, e)
            return False
        return True

    def retire(self, iface: IfName) -> bool:
        if iface == self._lanes.main().name:
            raise _main_refused(iface)
        try:
            was = self._host.retire(iface)
        except HostRefused as e:
            # конфига интерфейса в каталоге нет (уже погашен: удачное гашение уносит конфиг в `.conf.old`; или копия
            # легла на другой хост между финалом и гашением) — гасить нечего: строка окна снимается, иначе гашение
            # повторялось бы без конца
            if (e.refusal.code, e.refusal.why) != _NO_CONF:
                raise
            was = False
        finally:
            self._lanes.forget(iface)
        with self._store.snapshot():
            row = next((r for r in self._store.rows() if r.name == iface), None)
        # строка прежнего основного остаётся до снятия записей на нём (`drop`): по ней повтор их и найдёт
        if row is not None and row.role != "old":
            with self._store.tx():
                self._store.row_drop(iface)
        return was

    def drop(self, iface: IfName) -> bool:
        """Строка прежнего основного — прочь (записи на нём уже сняты). `False` — такой строки нет."""
        with self._store.snapshot():
            known = any(r.name == iface and r.role == "old" for r in self._store.rows())
        if not known:
            return False
        with self._store.tx():
            self._store.row_drop(iface)
        return True

    def settle(self) -> None:
        """Шаг старта: строка `main` прежнего процесса снимается, когда настройка имени её догнала; не догнала
        (запись оборвалась) — настройки дописываются, строка остаётся до следующего старта."""
        with self._store.snapshot():
            row = next((r for r in self._store.rows() if r.role == "main"), None)
        if row is None:
            return
        if str(self._conf.get(AWG_INTERFACE)) == row.name:
            with self._store.tx():
                self._store.mains_drop()
            return
        try:
            got = self._host.params(IfName(row.name))
        except HostRefused as e:
            log.warning("старт: настройки основного интерфейса %s не дописаны, порт не прочитан: %s", row.name, e)
            return
        if not self._settings(IfName(row.name), row.prefix, int(got.port or self._lanes.declared() or 0)):
            log.warning("старт: настройки основного интерфейса %s не дописаны, повтор следующим стартом", row.name)


__all__ = ["Window"]
