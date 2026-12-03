"""sweep.py — сверка пиров конфигов с устройствами базы.

Правда о пирах — база устройств; из файла сверка берёт одно: пир, которого сервер не заводил. Пир
устройства, стёртый из конфига мимо сервера, запись устройства не снимает: сверка возвращает его
одним вызовом службы хоста на интерфейс (`iface.rebuild`: пир в модель, файл целиком из модели, пир в
ядро без перезапуска) и говорит об этом одним событием на интерфейс. Пир, которого сервер не заводил,
молча не принимается — раньше его могло завести приложение в обход бота, теперь создавать пиры
некому, кроме сервера, и такой пир — ручная правка или чужое вмешательство: принять его молча
значило бы узаконить чужой доступ. Он встаёт в карантин (запись на профиле «Устройства без
пользователя» и пир в модели службы хоста), а с адресом устройства базы — снимается.

Адреса пира — его адреса IPv4 из всех строк `AllowedIPs` (IPv6 модель пира не несёт). В карантин встаёт
только пир ровно с одним адресом `/32` из подсети пользователей интерфейса: иного служба хоста в модель
не примет (`invalid`), а запись карантина без пира в модели вернулась бы возвратом и отравила бы общую
пачку `rebuild` — стёртые пиры настоящих устройств не возвращались бы никогда. Такой пир снимается
(`iface.peer_del`: файл пересобирается из модели, из ядра пир уходит) строкой журнала. По той же
причине возврат не берёт в пачку записи с адресом вне подсети, а пачку, отвергнутую `invalid`,
повторяет по одному пиру: один негодный пир не держит остальных. Подсеть не прочитана — «не знаю»:
чужие пиры интерфейса ждут следующей сверки, возврат идёт без отбора.

Порядок по интерфейсу: сначала возврат стёртых, затем чужие — пир устройства забирает свой адрес в
ядре раньше, чем сверка решает о чужом с тем же адресом. Сверка идёт по своему интерфейсу у каждого
устройства: при двух интерфейсах одиночное чтение объявило бы стёртыми всех, кто живёт на соседнем.
Нечитаемый конфиг (интерфейс задан, но лежит; файл ещё не создан) — «не знаю», а не «пиров нет»: по
нему сверка ничего не решает. Интерфейс окна обходится и без устройств на нём: между его подъёмом и
рождением первого двойника карантин на нём уже должен работать.

Служба хоста — вне транзакции базы: возврат и снятие идут до транзакции своих событий, пир карантина
встаёт в модель после транзакции записи карантина и её тревоги. Событие уже сделанного на хосте, чья
транзакция не прошла, сверка помнит и выпускает следующей: повтор сверки сделанного не увидит.

Отказ службы хоста при возврате — запись устройства остаётся, события нет, долгая задача сверяет снова
(`pending`). Отказ при карантине или снятии чужого — строка журнала и тоже повтор: запись карантина без
пира в модели вернётся возвратом как пир устройства. Строка об отказе — одна на причину, пока причина
держится: повторы сверки журнал не заполняют.
"""
from __future__ import annotations

import ipaddress
import logging
import threading
from dataclasses import dataclass
from typing import Callable, Final, Sequence

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Wire
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.lanes import Lane, Lanes, if_addrs, values
from awgbot.agent.peers.model import Back, Swept, Taken, Unknown
from awgbot.agent.peers.store import Store
from awgbot.agent.peers.subnet import user_subnet

from awgbot.core.iface.model import ConfPeer, Peer
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, Net4, WgKey, WgPriv

log = logging.getLogger("awgbot.agent.peers")

DEVICES_SHOWN: Final = 16                        # устройств в событии возврата; всего — `count`

_Net = ipaddress.IPv4Network
_Say = Callable[[], object]                      # выпуск события: поля собраны у самого выпуска
_Why = tuple[object, ...]                        # причина отказа для строки журнала


@dataclass(frozen=True)
class _Plan:
    lane: Lane
    back: list[Wire]                             # устройства интерфейса, чьих пиров нет в файле
    foreign: list[tuple[WgKey, list[_Net]]]      # пиры файла, которых сервер не заводил, с адресами IPv4


def _nets(p: ConfPeer) -> list[_Net]:
    """Адреса IPv4 пира из всех строк `AllowedIPs` по порядку, без повторов; IPv6 и негодное — мимо."""
    out: list[_Net] = []
    for v in [str(n) for n in p.ips] + values([str(a) for a in p.allowed]):
        try:
            net = ipaddress.ip_network(v, strict=False)
        except ValueError:
            continue
        if isinstance(net, _Net) and net not in out:
            out.append(net)
    return out


def _single(nets: Sequence[_Net], subnet: _Net) -> Addr4 | None:
    """Адрес пира, который служба хоста примет в модель: ровно один `/32` из подсети; иначе `None`."""
    if len(nets) != 1 or nets[0].prefixlen != 32 or nets[0].network_address not in subnet:
        return None
    return Addr4(str(nets[0].network_address))


def _inside(address: str, subnet: _Net) -> bool:
    try:
        return ipaddress.IPv4Address(address) in subnet
    except ValueError:
        return False


class Sweeper:
    def __init__(self, *, store: Store, lanes: Lanes, host: Host, devices: devices_api.Api, events: Emitter) -> None:
        self._store: Final = store
        self._lanes: Final = lanes
        self._host: Final = host
        self._devices: Final = devices
        self._events: Final = events
        self._lock: Final = threading.Lock()
        self._retry = False
        self._unsaid: list[_Say] = []            # события сделанного на хосте, чья транзакция не прошла
        self._said: set[_Why] = set()            # причины отказа, о которых строка уже есть

    def pending(self) -> bool:
        """Прошлая сверка не довела дело (отказ службы хоста): сверить снова и без правки."""
        with self._lock:
            return self._retry

    def _pending_put(self, on: bool) -> None:
        with self._lock:
            self._retry = on

    def sweep(self, noted: IfName | None = None) -> Swept:
        """`noted` — интерфейс, чью правку руками заметила долгая задача: событие `noted`, если сверка этого
        интерфейса пиров не возвращала."""
        try:
            return self._sweep(noted)
        except Exception:
            self._pending_put(True)
            raise

    # ── журнал и события ─────────────────────────────────────────────────────

    def _warn(self, hit: set[_Why], why: _Why, msg: str, *args: object) -> None:
        """Строка об отказе — одна, пока причина держится; повтор сверки — без строки."""
        hit.add(why)
        with self._lock:
            first = why not in self._said
            self._said.add(why)
        if first:
            log.warning(msg, *args)

    def _say(self, items: list[_Say]) -> None:
        """События одной транзакцией вместе с несказанными прежде; не прошла — все остаются на следующую."""
        with self._lock:
            batch, self._unsaid = self._unsaid + items, []
        if not batch:
            return
        try:
            with self._store.tx():
                for say in batch:
                    say()
        except BaseException:
            with self._lock:
                self._unsaid = batch + self._unsaid
            raise

    # ── чтение и план ────────────────────────────────────────────────────────

    def _plans(self, wires: list[Wire], hit: set[_Why]) -> tuple[list[_Plan], list[IfName]]:
        known = {w.public_key for w in wires}
        plans: list[_Plan] = []
        unread: list[IfName] = []
        for lane in self._lanes.lanes():
            try:
                peers = self._host.conf_peers(lane.name)
            except HostRefused as e:
                self._warn(hit, ("conf", lane.name), "сверка: конфиг %s не прочитан, пропускаю: %s", lane.name, e)
                unread.append(lane.name)
                continue
            in_file: dict[WgKey, list[_Net]] = {}
            for p in peers:
                nets = _nets(p)
                if nets:
                    in_file[p.pub] = nets
            back = [w for w in wires if w.iface == lane.name and w.public_key not in in_file]
            foreign = [(pub, nets) for pub, nets in in_file.items() if pub not in known]
            plans.append(_Plan(lane=lane, back=back, foreign=foreign))
        return plans, unread

    def _subnet(self, lane: Lane, hit: set[_Why]) -> _Net | None:
        """Подсеть пользователей интерфейса по его строкам `Address`; не узнать — `None`. Читается только
        при расхождении: сверка без дела к службе хоста сверх конфига не ходит."""
        try:
            got = user_subnet(if_addrs(self._host.addrs(lane.name)))
        except HostRefused as e:
            self._warn(hit, ("addrs", lane.name), "сверка: адреса %s не прочитаны: %s", lane.name, e)
            return None
        return _Net(str(got), strict=False) if got is not None else None

    # ── возврат стёртых ──────────────────────────────────────────────────────

    def _restore(self, plan: _Plan, hit: set[_Why]) -> tuple[list[Back], bool]:
        """Вернуть стёртые пиры интерфейса: возвращённые и «довела ли» (отказ службы хоста, кроме
        `invalid`, — нет: повтор; `invalid` повтором не лечится)."""
        iface = plan.lane.name
        subnet = self._subnet(plan.lane, hit)
        todo: list[tuple[Peer, Back]] = []
        for w in plan.back:
            if subnet is not None and not _inside(str(w.address), subnet):
                self._warn(hit, ("outside", int(w.device)), "сверка: устройство %s с адресом %s вне подсети %s — "
                           "не возвращаю", w.device, w.address, iface)
                continue
            try:
                s = self._devices.secret(w.device)
            except ApiError as e:
                log.info("сверка: устройство %s не прочитано (%s) — не возвращаю", w.device, e.name)
                continue
            todo.append((Peer(pub=s.public_key, psk=s.preshared_key, ips=(Net4(f"{s.address}/32"),)),
                         Back(device=w.device, name=w.name, iface=iface)))
        if not todo:
            return [], True
        try:
            self._host.rebuild(iface, [p for p, _ in todo])
            return [b for _, b in todo], True
        except HostRefused as e:
            if e.refusal.code != "invalid" or len(todo) == 1:
                self._warn(hit, ("rebuild", iface), "сверка: пиры устройств на %s не возвращены: %s", iface, e)
                return [], e.refusal.code == "invalid"
        # пачку отвергли целиком, а какой пир негоден — отказ не называет: по одному
        backs: list[Back] = []
        done = True
        for peer, back in todo:
            try:
                self._host.rebuild(iface, [peer])
                backs.append(back)
            except HostRefused as e:
                self._warn(hit, ("rebuild", iface, int(back.device)), "сверка: пир устройства %s на %s не "
                           "возвращён: %s", back.device, iface, e)
                done = done and e.refusal.code == "invalid"
        return backs, done

    # ── сверка ───────────────────────────────────────────────────────────────

    def _sweep(self, noted: IfName | None) -> Swept:
        hit: set[_Why] = set()
        wires = self._devices.wire()
        plans, unread = self._plans(wires, hit)
        done = True
        restored: dict[IfName, list[Back]] = {}
        for plan in plans:
            if not plan.back:
                continue
            got, ok = self._restore(plan, hit)
            done = done and ok
            if got:
                restored[plan.lane.name] = got
        # возврат сказан раньше, чем сверка решает о чужих
        self._say([self._restored(iface, backs) for iface, backs in restored.items()])
        unknown: list[Unknown] = []
        taken: list[Taken] = []
        done = self._strangers(plans, wires, unknown, taken, hit) and done
        say_noted = noted is not None and noted not in restored and noted not in unread
        self._say([lambda: self._events.emit(ev.evt_interface_config_edited, "noted", {"iface": str(noted)})]
                  if say_noted else [])
        with self._lock:
            self._said &= hit                    # причина ушла — следующий её отказ снова строкой
        self._pending_put(not done)
        return Swept(back=[b for backs in restored.values() for b in backs], unknown=unknown, taken=taken,
                     unread=unread)

    def _restored(self, iface: IfName, backs: list[Back]) -> _Say:
        return lambda: self._events.emit(ev.evt_interface_config_edited, "restored", {
            "iface": str(iface), "count": len(backs),
            "devices": [{"id": int(b.device), "name": str(b.name)} for b in backs[:DEVICES_SHOWN]]})

    def _strangers(self, plans: list[_Plan], wires: list[Wire], unknown: list[Unknown], taken: list[Taken],
                   hit: set[_Why]) -> bool:
        """Чужие пиры всех интерфейсов; `False` — что-то не доведено, повторить."""
        done = True
        psk: WgPriv | None = None
        psk_read = False
        for plan in plans:
            if not plan.foreign:
                continue
            iface = plan.lane.name
            subnet = self._subnet(plan.lane, hit)
            if subnet is None:
                done = False                     # не узнать, чей адрес годен: чужие ждут следующей сверки
                continue
            for pub, nets in plan.foreign:
                ip = _single(nets, subnet)
                if ip is None:
                    done = self._outside(iface, pub, nets, hit) and done
                    continue
                if not psk_read:
                    psk_read = True
                    try:
                        psk = WgPriv(self._host.psk())
                    except HostRefused as e:
                        self._warn(hit, ("psk",), "сверка: общий ключ сервера не прочитан — чужие пиры разберу "
                                   "следующей: %s", e)
                if psk is None:
                    done = False
                    continue
                done = self._foreign(iface, pub, ip, psk, wires, unknown, taken, hit) and done
        return done

    def _outside(self, iface: IfName, pub: WgKey, nets: list[_Net], hit: set[_Why]) -> bool:
        """Чужой пир не с одним адресом подсети: модель службы хоста его не примет — снять."""
        shown = ", ".join(str(n) for n in nets)
        try:
            self._host.peer_del(iface, pub)
        except HostRefused as e:
            self._warn(hit, ("del", iface, pub), "сверка: чужой пир с адресами %s не снят с %s: %s", shown, iface, e)
            return False
        log.warning("сверка: чужой пир с адресами %s на %s — не один адрес подсети интерфейса, снят", shown, iface)
        return True

    def _foreign(self, iface: IfName, pub: WgKey, ip: Addr4, psk: WgPriv, wires: list[Wire],
                 unknown: list[Unknown], taken: list[Taken], hit: set[_Why]) -> bool:
        """Чужой пир: карантин либо снятие. `False` — служба хоста отказала, повторить."""
        with self._store.tx():
            device = self._devices.quarantine(pub, psk, ip, iface)
            if device is not None:
                # срочное: это событие безопасности, а не информационная строка
                self._events.emit(ev.evt_interface_foreign_peer_found, "quarantined", {"address": str(ip)})
        if device is not None:
            unknown.append(Unknown(device=device, address=ip, iface=iface))
            try:
                self._host.peer_put(iface, Peer(pub=pub, psk=psk, ips=(Net4(f"{ip}/32"),)))
            except HostRefused as e:
                self._warn(hit, ("put", iface, str(ip)), "сверка: пир карантина %s не записан в модель %s: %s", ip,
                           iface, e)
                return False
            return True
        holder = next((w for w in wires if w.address == ip and w.iface == iface), None) \
            or next((w for w in wires if w.address == ip), None)
        if holder is None:
            self._warn(hit, ("holder", iface, str(ip)), "сверка: адрес чужого пира %s на %s занят, а чьё это "
                       "устройство — не нашёл; оставляю", ip, iface)
            return True
        try:
            self._host.peer_del(iface, pub)
        except HostRefused as e:
            self._warn(hit, ("del", iface, pub), "сверка: чужой пир с адресом устройства %s не снят с %s: %s", ip,
                       iface, e)
            return False
        taken.append(Taken(address=ip, iface=iface, device=holder.device))
        self._say([lambda: self._events.emit(ev.evt_interface_foreign_peer_found, "taken", {
            "address": str(ip), "device": {"id": int(holder.device), "name": str(holder.name)}})])
        return True


__all__ = ["DEVICES_SHOWN", "Sweeper"]
