"""sweep.py — сверка пиров конфигов с устройствами базы.

Правда о пирах — база устройств; из файла сверка берёт одно: пир, которого сервер не заводил. Пир
устройства, стёртый из конфига мимо сервера, запись устройства не снимает: сверка возвращает его
одним вызовом службы хоста на интерфейс (`iface.rebuild`: пир в модель, файл целиком из модели, пир в
ядро без перезапуска) и говорит об этом одним событием на интерфейс. Пир, которого сервер не заводил,
молча не принимается — раньше его могло завести приложение в обход бота, теперь создавать пиры
некому, кроме сервера, и такой пир — ручная правка или чужое вмешательство: принять его молча
значило бы узаконить чужой доступ. Он встаёт в карантин (запись на профиле «Устройства без
пользователя» и пир в модели службы хоста), а с адресом устройства базы — снимается.

Порядок по интерфейсу: сначала возврат стёртых, затем чужие — пир устройства забирает свой адрес в
ядре раньше, чем сверка решает о чужом с тем же адресом. Сверка идёт по своему интерфейсу у каждого
устройства: при двух интерфейсах одиночное чтение объявило бы стёртыми всех, кто живёт на соседнем.
Нечитаемый конфиг (интерфейс задан, но лежит; файл ещё не создан) — «не знаю», а не «пиров нет»: по
нему сверка ничего не решает. Интерфейс окна обходится и без устройств на нём: между его подъёмом и
рождением первого двойника карантин на нём уже должен работать.

Отказ службы хоста при возврате — запись устройства остаётся, события нет, следующий ответ
`conf_wait` сверяет снова (`pending`). Отказ при карантине или снятии чужого — строка журнала и тоже
повтор: запись карантина без пира в модели вернётся возвратом как пир устройства.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Final

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Wire
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.api import Following
from awgbot.agent.peers.lanes import Lanes, if_addrs
from awgbot.agent.peers.model import Back, Swept, Taken, Unknown
from awgbot.agent.peers.store import Store
from awgbot.agent.quorum import model as quorum_model
from awgbot.core.iface.model import Peer
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Addr4, IfName, Net4, WgKey, WgPriv

log = logging.getLogger("awgbot.agent.peers")

DEVICES_SHOWN: Final = 16                        # устройств в событии возврата; всего — `count`


@dataclass(frozen=True)
class _Plan:
    iface: IfName
    back: list[Wire]                             # устройства интерфейса, чьих пиров нет в файле
    foreign: list[tuple[WgKey, Addr4]]           # пиры файла, которых сервер не заводил


def _peer_ip(allowed: list[str]) -> Addr4 | None:
    """Адрес пира — из последней строки `AllowedIPs`, до длины префикса."""
    if not allowed:
        return None
    ip = allowed[-1].strip().split("/")[0].split(",")[0].strip()
    return Addr4(ip) if SHAPES[Addr4](ip) else None


class Sweeper:
    def __init__(self, *, store: Store, lanes: Lanes, host: Host, devices: devices_api.Api,
                 following: Bind[Following], events: Emitter) -> None:
        self._store: Final = store
        self._lanes: Final = lanes
        self._host: Final = host
        self._devices: Final = devices
        self._following: Final = following
        self._events: Final = events
        self._lock: Final = threading.Lock()
        self._retry = False
        self._probes_told: set[str] = set()

    def pending(self) -> bool:
        """Прошлая сверка не довела дело (отказ службы хоста): сверить снова и без правки."""
        with self._lock:
            return self._retry

    def _pending_put(self, on: bool) -> None:
        with self._lock:
            self._retry = on

    def sweep(self, noted: IfName | None = None) -> Swept:
        """`noted` — интерфейс, чью правку руками заметила долгая задача: одной транзакцией со сверкой —
        событие `noted`, если сверка этого интерфейса пиров не возвращала."""
        try:
            return self._sweep(noted)
        except Exception:
            self._pending_put(True)
            raise

    # ── чтение и план ────────────────────────────────────────────────────────

    def _plans(self, wires: list[Wire]) -> tuple[list[_Plan], list[IfName]]:
        known = {w.public_key for w in wires}
        plans: list[_Plan] = []
        unread: list[IfName] = []
        for lane in self._lanes.lanes():
            try:
                peers = self._host.conf_peers(lane.name)
                addrs = if_addrs(self._host.addrs(lane.name))
            except HostRefused as e:
                log.warning("сверка: конфиг %s не прочитан, пропускаю: %s", lane.name, e)
                unread.append(lane.name)
                continue
            in_file: dict[WgKey, Addr4] = {}
            for p in peers:
                allowed = [str(a) for a in p.allowed] or [str(n) for n in p.ips]
                if quorum_model.is_probe_peer(addrs, allowed):
                    if p.pub not in self._probes_told:
                        self._probes_told.add(p.pub)
                        log.info("сверка: пир %s… в блоке зондов кворума — не устройство, пропущен", p.pub[:8])
                    continue
                ip = _peer_ip(allowed)
                if ip is not None:
                    in_file[p.pub] = ip
            back = [w for w in wires if w.iface == lane.name and w.public_key not in in_file]
            foreign = [(pub, ip) for pub, ip in in_file.items() if pub not in known]
            plans.append(_Plan(iface=lane.name, back=back, foreign=foreign))
        return plans, unread

    # ── сверка ───────────────────────────────────────────────────────────────

    def _restore(self, plan: _Plan) -> list[Back] | None:
        """Вернуть стёртые пиры интерфейса; отказ службы хоста — `None`."""
        peers: list[Peer] = []
        backs: list[Back] = []
        for w in plan.back:
            try:
                s = self._devices.secret(w.device)
            except ApiError as e:
                log.info("сверка: устройство %s не прочитано (%s) — не возвращаю", w.device, e.name)
                continue
            peers.append(Peer(pub=s.public_key, psk=s.preshared_key, ips=(Net4(f"{s.address}/32"),)))
            backs.append(Back(device=w.device, name=w.name, iface=plan.iface))
        if not peers:
            return []
        try:
            self._host.rebuild(plan.iface, peers)
        except HostRefused as e:
            log.warning("сверка: пиры устройств на %s не возвращены: %s", plan.iface, e)
            return None
        return backs

    def _sweep(self, noted: IfName | None) -> Swept:
        if self._following.get().following():
            # устройства решает второй сервер пары: сверка ничего не возвращает, не заводит и не снимает
            self._pending_put(False)
            return Swept(back=[], unknown=[], taken=[], unread=[], following=True)
        wires = self._devices.wire()
        plans, unread = self._plans(wires)
        failed = False
        restored: dict[IfName, list[Back]] = {}
        for plan in plans:
            if not plan.back:
                continue
            got = self._restore(plan)
            if got is None:
                failed = True
            elif got:
                restored[plan.iface] = got
        foreign = [(plan.iface, pub, ip) for plan in plans for pub, ip in plan.foreign]
        psk: WgPriv | None = None
        if foreign:
            try:
                psk = WgPriv(self._host.psk())
            except HostRefused as e:
                log.warning("сверка: общий ключ сервера не прочитан — чужие пиры разберу следующей: %s", e)
                failed = True
        unknown: list[Unknown] = []
        taken: list[Taken] = []
        say_noted = noted is not None and noted not in restored and noted not in unread
        if restored or (foreign and psk is not None) or say_noted:
            with self._store.tx():
                for iface, backs in restored.items():
                    self._events.emit(ev.evt_interface_config_edited, "restored", {
                        "iface": str(iface), "count": len(backs),
                        "devices": [{"id": int(b.device), "name": str(b.name)} for b in backs[:DEVICES_SHOWN]]})
                if psk is not None:
                    for iface, pub, ip in foreign:
                        if not self._foreign(iface, pub, ip, psk, wires, unknown, taken):
                            failed = True
                if say_noted and noted is not None:
                    self._events.emit(ev.evt_interface_config_edited, "noted", {"iface": str(noted)})
        self._pending_put(failed)
        return Swept(back=[b for backs in restored.values() for b in backs], unknown=unknown, taken=taken,
                     unread=unread, following=False)

    def _foreign(self, iface: IfName, pub: WgKey, ip: Addr4, psk: WgPriv, wires: list[Wire],
                 unknown: list[Unknown], taken: list[Taken]) -> bool:
        """Чужой пир: карантин либо снятие. `False` — служба хоста отказала, повторить."""
        device = self._devices.quarantine(pub, psk, ip, iface)
        if device is not None:
            unknown.append(Unknown(device=device, address=ip, iface=iface))
            # срочное: это событие безопасности, а не информационная строка
            self._events.emit(ev.evt_interface_foreign_peer_found, "quarantined", {"address": str(ip)})
            try:
                self._host.peer_put(iface, Peer(pub=pub, psk=psk, ips=(Net4(f"{ip}/32"),)))
            except HostRefused as e:
                log.warning("сверка: пир карантина %s не записан в модель %s: %s", ip, iface, e)
                return False
            return True
        holder = next((w for w in wires if w.address == ip and w.iface == iface), None) \
            or next((w for w in wires if w.address == ip), None)
        if holder is None:
            log.warning("сверка: адрес чужого пира %s на %s занят, а чьё это устройство — не нашёл; оставляю", ip,
                        iface)
            return True
        try:
            self._host.peer_del(iface, pub)
        except HostRefused as e:
            log.warning("сверка: чужой пир с адресом устройства %s не снят с %s: %s", ip, iface, e)
            return False
        taken.append(Taken(address=ip, iface=iface, device=holder.device))
        self._events.emit(ev.evt_interface_foreign_peer_found, "taken",
                          {"address": str(ip), "device": {"id": int(holder.device), "name": str(holder.name)}})
        return True


__all__ = ["DEVICES_SHOWN", "Sweeper"]
