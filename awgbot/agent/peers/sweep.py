"""sweep.py — сверка пиров конфигов с устройствами базы.

Правда о пирах — база устройств; из файла сверка берёт одно: пир, которого сервер не заводил. Пир
устройства, стёртый из конфига мимо сервера, запись устройства не снимает: сверка возвращает его
одним вызовом службы хоста на интерфейс (`iface.rebuild`: пир в модель, файл целиком из модели, пир в
ядро без перезапуска) и говорит об этом одним событием на интерфейс. Пир, которого сервер не заводил,
молча не принимается — раньше его могло завести приложение в обход бота, теперь создавать пиры
некому, кроме сервера, и такой пир — ручная правка или чужое вмешательство: принять его молча
значило бы узаконить чужой доступ. Он встаёт в карантин (запись на профиле «Устройства без
пользователя» и пир в модели службы хоста), а с адресом устройства базы — снимается. Тревога — всегда.

Адреса пира — его адреса IPv4 из всех строк `AllowedIPs` (IPv6 модель пира не несёт). Подсети пользователей
интерфейса — сети всех его адресов вне блока зондов (`subnet.user_nets`): прежняя сверка подсетью пира не
ограничивала, и пир второй подсети чужим не был. В карантин пир встаёт с единственным своим `/32` из подсетей
пользователей — в модель только он (прочие адреса пира служба хоста и не приняла бы). Нет такого `/32` или их
несколько (адреса шире, вне подсетей, только IPv6) — пир снимается (`iface.peer_del`: файл пересобирается из
модели, из ядра пир уходит) с тревогой `removed`: запись карантина без пира в модели вернулась бы возвратом и
отравила бы общую пачку `rebuild` — стёртые пиры настоящих устройств не возвращались бы никогда. В событии
снятия адреса пира — первые `ADDRESSES_KEPT` значений, каждое не длиннее `ADDRESS_CHARS`, сколько не вошло —
отдельным числом `more`: пир с сотнями значений иначе дал бы тревогу длиннее одного сообщения, и она не дошла
бы; пометкой в самих значениях число не идёт — значение пира, похожее на пометку, шаблон принял бы за число. В
строке журнала о чужом пире — начало ключа и все значения, каждое не длиннее `ADDRESS_CHARS`: длиной сообщения
она не ограничена, а опознать снятый пир администратору больше нечем.

Пир без `AllowedIPs` не трогается, как прежде: трафика он не берёт. Пир, чьи значения все в блоке зондов, —
остаток прежней установки (о нём строка журнала, одна на ключ) и не трогается, пока подсети пользователей
интерфейса блок не пересекают; пересекают — адрес блока может быть адресом пользователя, и такой пир сверяется
как любой чужой. Правило судится по значениям строк `Address` как записаны (`subnet.probes_apart`), как и
прежде: значения вне блока, включая IPv6, мусор и адрес без префикса, — подсети пользователей; их нет вовсе —
блок не пересекается, правило действует; все значения в блоке — пересекается, правило не действует. Адреса не
прочитаны — пир блока тоже остаётся со строкой журнала: снимать его вслепую нельзя, а решит о нём следующая
сверка, прочитавшая адреса. По той же причине, что и снятие, возврат не берёт в пачку записи с адресом вне
подсетей, а пачку, отвергнутую за адрес пира (`invalid{why: ips}` — у пересборки такая причина бывает только за
пиры возврата), повторяет по одному пиру: один негодный пир не держит остальных; иной отказ в этом повторе его
обрывает — служба хоста, отказавшая одному, откажет и прочим. Подсети читаются раз на интерфейс за сверку. Не
прочитаны — «не знаю»: интерфейс ждёт следующей сверки целиком. У интерфейса нет подсети пользователей —
строка журнала, по нему сверка ничего не решает и повтора не ждёт: его даст только правка.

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
from dataclasses import dataclass, replace
from typing import Callable, Final, Sequence

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Wire
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.lanes import Lane, Lanes, if_addrs, values
from awgbot.agent.peers.model import Back, Removed, Swept, Taken, Unknown
from awgbot.agent.peers.store import Store
from awgbot.agent.peers.subnet import probe_route, probes_apart, user_nets

from awgbot.core.iface.model import ConfPeer, Peer
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, IfName, Net4, WgKey, WgPriv

log = logging.getLogger("awgbot.agent.peers")

DEVICES_SHOWN: Final = 16                        # устройств в событии возврата; всего — `count`
ADDRESSES_KEPT: Final = 16                       # значений `AllowedIPs` в событии снятия; сколько прочих — `more`
ADDRESS_CHARS: Final = 48                        # значение длиннее (мусор строки, не адрес) — обрезается с «…»

_Net = ipaddress.IPv4Network
_Say = Callable[[], object]                      # выпуск события: поля собраны у самого выпуска
_Why = tuple[object, ...]                        # причина отказа для строки журнала


@dataclass(frozen=True)
class _Stranger:
    pub: WgKey
    nets: list[_Net]                             # адреса IPv4
    shown: str                                   # значения `AllowedIPs` как записаны, в пределах события снятия
    more: int                                    # сколько значений в `shown` не вошло
    logged: str                                  # для строки журнала: все значения, каждое в пределе


@dataclass(frozen=True)
class _Plan:
    lane: Lane
    back: list[Wire]                             # устройства интерфейса, чьих пиров нет в файле
    foreign: list[_Stranger]                     # пиры файла, которых сервер не заводил
    probes: list[_Stranger]                      # из них — с одними адресами блока зондов: решает правило зондов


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


def _raw(p: ConfPeer) -> list[str]:
    """Значения `AllowedIPs` пира как записаны, без повторов; строк нет — адреса из разбора."""
    out: list[str] = []
    for v in values([str(a) for a in p.allowed]) or [str(n) for n in p.ips]:
        if v not in out:
            out.append(v)
    return out


def _kept(raw: list[str]) -> tuple[str, int]:
    """Поля `addresses` и `more` события снятия: первые значения как записаны, каждое в пределе, и сколько не
    вошло."""
    return ", ".join(_clip(v) for v in raw[:ADDRESSES_KEPT]), max(0, len(raw) - ADDRESSES_KEPT)


def _clip(v: str) -> str:
    """Значение длиннее предела (мусор строки, не адрес) — обрезано с «…»."""
    return v if len(v) <= ADDRESS_CHARS else v[:ADDRESS_CHARS - 1] + "…"


def _single(nets: Sequence[_Net], subnets: Sequence[_Net]) -> Addr4 | None:
    """Адрес карантина: единственный `/32` пира из подсетей пользователей; нет такого или их несколько — `None`."""
    hits = [n for n in nets if n.prefixlen == 32 and any(n.network_address in s for s in subnets)]
    return Addr4(str(hits[0].network_address)) if len(hits) == 1 else None


def _bad_ips(e: HostRefused) -> bool:
    """Пачку возврата отвергли за адрес пира — повтор по одному найдёт негодный; иное по одному не лечится.
    По `path` не судить: перевод отказа службы хоста хранит его только у `failed`, а у пересборки причина `ips`
    и так бывает только за пиры возврата."""
    return e.refusal.code == "invalid" and e.refusal.why == "ips"


def _inside(address: str, subnets: Sequence[_Net]) -> bool:
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return any(ip in s for s in subnets)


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
        self._probes: set[WgKey] = set()         # пиры блока зондов, о которых строка уже есть

    def pending(self) -> bool:
        """Прошлая сверка не довела дело (отказ службы хоста): сверить снова и без правки."""
        with self._lock:
            return self._retry

    def unsaid(self) -> bool:
        """Есть события сделанного на хосте, чья транзакция не прошла: сверить на следующем ответе, без паузы."""
        with self._lock:
            return bool(self._unsaid)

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
        # прежний основной — не интерфейс сервера: возвращать пиры в его конфиг некому и незачем
        for lane in self._lanes.served():
            try:
                peers = self._host.conf_peers(lane.name)
            except HostRefused as e:
                self._warn(hit, ("conf", lane.name), "сверка: конфиг %s не прочитан, пропускаю: %s", lane.name, e)
                unread.append(lane.name)
                continue
            in_file: set[WgKey] = set()
            foreign: dict[WgKey, _Stranger] = {}
            probes: dict[WgKey, _Stranger] = {}
            for p in peers:
                nets = _nets(p)
                if nets:
                    in_file.add(p.pub)
                raw = _raw(p)
                if p.pub in known or p.pub in foreign or p.pub in probes or not raw:
                    continue                     # без `AllowedIPs` пир трафика не берёт — не трогаем
                shown, more = _kept(raw)
                stranger = _Stranger(pub=p.pub, nets=nets, shown=shown, more=more,
                                     logged=", ".join(_clip(v) for v in raw))
                (probes if all(probe_route(v) for v in raw) else foreign)[p.pub] = stranger
            back = [w for w in wires if w.iface == lane.name and w.public_key not in in_file]
            plans.append(_Plan(lane=lane, back=back, foreign=list(foreign.values()), probes=list(probes.values())))
        return plans, unread

    def _probe(self, s: _Stranger) -> None:
        """Пир блока зондов при действующем правиле — остаток прежней установки, не устройство: строка одна
        на ключ."""
        with self._lock:
            first = s.pub not in self._probes
            self._probes.add(s.pub)
        if first:
            log.info("сверка: пир %s… (%s) в блоке зондов кворума — не устройство, пропущен", s.pub[:8], s.logged)

    def _subnets(self, lane: Lane, hit: set[_Why]) -> tuple[list[_Net], bool, bool]:
        """Подсети пользователей интерфейса по его строкам `Address`, «прочитаны ли адреса» и «действует ли
        правило зондов»: отказ службы хоста — `([], False, True)`, повтор; подсетей нет — `([], True, …)`,
        строка журнала, повтор не нужен. Подсети — из адресов, прошедших проверку формы; правило зондов — по
        значениям как записаны и без подсетей. Адреса не прочитаны — правило считается действующим: пир блока
        не трогается до сверки, которая их прочтёт. Читаются только при расхождении или пире блока зондов:
        сверка без дела к службе хоста сверх конфига не ходит."""
        try:
            lines = self._host.addrs(lane.name)
        except HostRefused as e:
            self._warn(hit, ("addrs", lane.name), "сверка: адреса %s не прочитаны: %s", lane.name, e)
            return [], False, True
        apart = probes_apart(values(lines))
        nets = [_Net(str(n), strict=False) for n in user_nets(if_addrs(lines))]
        if not nets:
            self._warn(hit, ("subnet", lane.name), "сверка: у %s нет подсети пользователей — пиры не сверяю",
                       lane.name)
        return nets, True, apart

    # ── возврат стёртых ──────────────────────────────────────────────────────

    def _restore(self, plan: _Plan, subnet: list[_Net], hit: set[_Why]) -> tuple[list[Back], bool]:
        """Вернуть стёртые пиры интерфейса: возвращённые и «довела ли». Пачку отвергли за адрес пира — по
        одному пиру: негодный остаётся без повтора, иной отказ в этом обходе — «не довела». Пачку отвергли
        иначе: `invalid` повтором не лечится — «довела»; прочий отказ — «не довела», повтор."""
        iface = plan.lane.name
        todo: list[tuple[Peer, Back]] = []
        for w in plan.back:
            if not _inside(str(w.address), subnet):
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
            if not _bad_ips(e) or len(todo) == 1:
                self._warn(hit, ("rebuild", iface), "сверка: пиры устройств на %s не возвращены: %s", iface, e)
                return [], e.refusal.code == "invalid"
        # пачку отвергли за адрес пира, а какой пир негоден — отказ не называет: по одному
        backs: list[Back] = []
        for peer, back in todo:
            try:
                self._host.rebuild(iface, [peer])
                backs.append(back)
            except HostRefused as e:
                self._warn(hit, ("rebuild", iface, int(back.device)), "сверка: пир устройства %s на %s не "
                           "возвращён: %s", back.device, iface, e)
                if not _bad_ips(e):
                    # отказ не о пире: прочим служба хоста откажет так же, а пересборка на каждого идёт под
                    # замком долгой задачи; доведёт следующая сверка
                    return backs, False
        return backs, True

    # ── сверка ───────────────────────────────────────────────────────────────

    def _sweep(self, noted: IfName | None) -> Swept:
        hit: set[_Why] = set()
        wires = self._devices.wire()
        found, unread = self._plans(wires, hit)
        done = True
        subnets: dict[IfName, list[_Net]] = {}   # раз на интерфейс за сверку: и возврату, и чужим
        plans: list[_Plan] = []
        for plan in found:
            if not (plan.back or plan.foreign or plan.probes):
                continue
            nets, read, apart = self._subnets(plan.lane, hit)
            if nets:
                subnets[plan.lane.name] = nets
            elif not read:
                done = False                     # не узнать, чей адрес годен: интерфейс ждёт следующей сверки
            if apart:
                for s in plan.probes:
                    self._probe(s)
            elif nets:
                plan = replace(plan, foreign=plan.foreign + plan.probes)
            plans.append(replace(plan, probes=[]))
        restored: dict[IfName, list[Back]] = {}
        for plan in plans:
            if not plan.back or plan.lane.name not in subnets:
                continue
            got, ok = self._restore(plan, subnets[plan.lane.name], hit)
            done = done and ok
            if got:
                restored[plan.lane.name] = got
        # возврат сказан раньше, чем сверка решает о чужих
        self._say([self._restored(iface, backs) for iface, backs in restored.items()])
        unknown: list[Unknown] = []
        taken: list[Taken] = []
        removed: list[Removed] = []
        done = self._strangers(plans, subnets, wires, unknown, taken, removed, hit) and done
        say_noted = noted is not None and noted not in restored and noted not in unread
        self._say([lambda: self._events.emit(ev.evt_interface_config_edited, "noted", {"iface": str(noted)})]
                  if say_noted else [])
        with self._lock:
            self._said &= hit                    # причина ушла — следующий её отказ снова строкой
        self._pending_put(not done)
        return Swept(back=[b for backs in restored.values() for b in backs], unknown=unknown, taken=taken,
                     removed=removed, unread=unread)

    def _restored(self, iface: IfName, backs: list[Back]) -> _Say:
        return lambda: self._events.emit(ev.evt_interface_config_edited, "restored", {
            "iface": str(iface), "count": len(backs),
            "devices": [{"id": int(b.device), "name": str(b.name)} for b in backs[:DEVICES_SHOWN]]})

    def _strangers(self, plans: list[_Plan], subnets: dict[IfName, list[_Net]], wires: list[Wire],
                   unknown: list[Unknown], taken: list[Taken], removed: list[Removed], hit: set[_Why]) -> bool:
        """Чужие пиры интерфейсов с известной подсетью; `False` — что-то не доведено, повторить."""
        done = True
        psk: WgPriv | None = None
        psk_read = False
        for plan in plans:
            iface = plan.lane.name
            nets = subnets.get(iface)
            if not plan.foreign or not nets:
                continue
            for s in plan.foreign:
                pub = s.pub
                ip = _single(s.nets, nets)
                if ip is None:
                    gone = self._outside(iface, s, hit)
                    if gone:
                        removed.append(Removed(pub=pub, iface=iface))
                    done = gone and done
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

    def _outside(self, iface: IfName, s: _Stranger, hit: set[_Why]) -> bool:
        """Чужой пир без единственного `/32` подсетей пользователей: модель службы хоста его не примет — снять с
        тревогой."""
        try:
            self._host.peer_del(iface, s.pub)
        except HostRefused as e:
            self._warn(hit, ("del", iface, s.pub), "сверка: чужой пир %s… с адресами %s не снят с %s: %s",
                       s.pub[:8], s.logged, iface, e)
            return False
        log.warning("сверка: чужой пир %s… с адресами %s на %s — не один адрес подсети интерфейса, снят",
                    s.pub[:8], s.logged, iface)
        self._say([lambda: self._events.emit(ev.evt_interface_foreign_peer_found, "removed", {
            "addresses": s.shown, "iface": str(iface), "more": s.more})])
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
