"""lanes.py — интерфейсы сервера и память их параметров.

Основной интерфейс — настройка `app.awg.interface` (с финала переезда, пока настройки не догнали, —
строка `peer_iface` с ролью `main`), интерфейс окна переезда — строка с ролью `moving`, прежний основной
после финала до снятия записей на нём — строка с ролью `old`.

Прежний основной с финала — не интерфейс сервера, а хвост к уборке: служба хоста о нём не спрашивается ни до
гашения, ни после (подсеть — по префиксу строки, порта нет). Нужного от неё нет никому: адрес резолвера его
подсети снимается уже на финале, записи на нём — карантин, служебный профиль и записи без ключа; а чтение по имени
после гашения заново завело бы у неё модель погашенного интерфейса из оставшегося конфига. Сверка, наблюдение
конфигов, перечни интерфейсов и имён (`served`) его не называют — его называет только `former`; `params`,
`occupied` и запись пира — отказ «не интерфейс сервера», снятие пира — «не было».

Параметры интерфейса (открытый ключ, порт, параметры протокола), общий ключ и строки `Address`
помнятся на `MEMO_S` по интерфейсу: на время переезда интерфейсов два, и общая память отдала бы
конфигам нового интерфейса старый порт, старый ключ сервера и старую обфускацию — превью выглядит
нормально, а не подключается никто. Память сбрасывают правки интерфейса этим модулем (адреса,
заведение, финал, снятие) и правка конфига руками.

Отказ по сроку (`timeout`: служба хоста на сокете есть, а не отвечает) помнится тем же ключом не дольше срока
одного чтения (`LOCAL_READ`) от момента, когда отказ пришёл: иначе каждое из десятков обращений шага ждало бы
срок заново. Отдаётся тот же отказ — значения из него не получается. Дольше (`MEMO_S`) нельзя: ожившая служба
хоста минутами давала бы «не узнать», а мягкий `iface` — подсеть из настроек. Прочие отказы не помнятся: `busy`
пройдёт за миллисекунды; обрыв (`unavailable{io | closed}`) и пропавшую службу хоста пережидает транспорт —
следующий вызов дождётся поднявшейся службы хоста, а память дала бы ложное «не узнать»; предметный ответ ждать
не заставлял. Стирают отказ `forget` и удачное чтение.

Подсеть пользователей интерфейса — первый адрес вне блока зондов (`subnet.user_subnet`)
по строкам `Address`; адресов не узнать — по настройке подсети (у окна — по префиксу его строки).
"""
from __future__ import annotations

import ipaddress
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers._host import Host
from awgbot.agent.peers.model import (AWG_INTERFACE, NO_IFACE, SERVER_PORT, SUBNET_CIDR, SUBNET_PREFIX, Iface,
                                      IfaceRole, Opt, Params)
from awgbot.agent.peers.store import Store
from awgbot.agent.peers.subnet import user_subnet
from awgbot.common import timeouts
from awgbot.core.iface.model import Params as HostParams
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.proto.types import SHAPES, IfAddr4, IfName, Net4, Port, WgKey, WgPriv

log = logging.getLogger("awgbot.agent.peers")

MEMO_S: Final = 600


@dataclass(frozen=True)
class _Memo:
    params: HostParams
    psk: str
    addrs: tuple[IfAddr4, ...]
    at: datetime


@dataclass(frozen=True)
class _Miss:
    refusal: HostRefusal
    at: datetime


@dataclass(frozen=True)
class Lane:
    """Интерфейс сервера, как его знает модуль: имя, роль, префикс подсети из настроек или строки."""
    name: IfName
    role: IfaceRole
    prefix: str


def values(lines: Sequence[str]) -> list[str]:
    """Значения через запятую из строк конфига, без комментария в конце строки."""
    return [v.strip() for line in lines for v in str(line or "").split("#", 1)[0].split(",") if v.strip()]


def if_addrs(lines: Sequence[str]) -> tuple[IfAddr4, ...]:
    """Адреса интерфейса из строк `Address`; не по форме — пропущены."""
    return tuple(IfAddr4(v) for v in values(lines) if SHAPES[IfAddr4](v))


def _covers(cidr: str, prefix: str) -> bool:
    try:
        return ipaddress.IPv4Network(f"{prefix}.0/24").subnet_of(ipaddress.IPv4Network(cidr, strict=False))
    except ValueError:
        return False


def no_iface(iface: str) -> ApiError:
    return ApiError("failed", {"why": NO_IFACE, "iface": iface})


# отказ службы хоста «интерфейса не знаю» (ни конфига в каталоге, ни модели, ни выданной отметки) — состояние
# хоста, а не сбой: `iface.retire` — уходить нечему, `iface.conf_wait` — ждать конфиг; прочие `invalid` — отказ
NO_CONF: Final = ("invalid", "unknown")


def no_conf(r: HostRefusal) -> bool:
    return (r.code, r.why) == NO_CONF


class Lanes:
    def __init__(self, *, store: Store, host: Host, conf: Conf, clock: Clock) -> None:
        self._store: Final = store
        self._host: Final = host
        self._conf: Final = conf
        self._clock: Final = clock
        self._lock: Final = threading.Lock()
        self._memo: dict[str, _Memo] = {}
        self._missed: dict[str, _Miss] = {}
        # интерфейсы, о которых «параметры не прочитаны» уже сказано: строка — одна до первого удачного
        # чтения, а не на каждое обращение (без службы хоста их десятки за шаг)
        self._unread: set[str] = set()

    # ── какие интерфейсы ─────────────────────────────────────────────────────

    def lanes(self) -> list[Lane]:
        """Основной первым, затем интерфейс окна, пока он заведён, затем прежний основной, пока его строка стоит
        (и после гашения — до `iface_drop`)."""
        with self._store.snapshot():
            rows = self._store.rows()
        main = next((r for r in rows if r.role == "main"), None)
        first = (Lane(IfName(main.name), "main", main.prefix) if main is not None
                 else Lane(IfName(str(self._conf.get(AWG_INTERFACE))), "main", str(self._conf.get(SUBNET_PREFIX))))
        rest = [r for r in rows if r.name != first.name]
        return ([first] + [Lane(IfName(r.name), "moving", r.prefix) for r in rest if r.role == "moving"]
                + [Lane(IfName(r.name), "old", r.prefix) for r in rest if r.role == "old"])

    def served(self) -> list[Lane]:
        """Интерфейсы, которые модуль обслуживает: основной и окно переезда, без прежнего основного."""
        return [x for x in self.lanes() if x.role != "old"]

    def main(self) -> Lane:
        return self.lanes()[0]

    def lane(self, iface: str) -> Lane:
        """Интерфейс сервера по имени; не он — `failed{why: no_iface}`."""
        found = next((x for x in self.lanes() if x.name == iface), None)
        if found is None:
            raise no_iface(iface)
        return found

    def declared(self) -> Port | None:
        port = int(self._conf.get(SERVER_PORT) or 0)
        return Port(port) if 0 < port <= 65535 else None

    # ── память параметров ────────────────────────────────────────────────────

    def forget(self, iface: str | None = None) -> None:
        with self._lock:
            if iface is None:
                self._memo.clear()
                self._missed.clear()
            else:
                self._memo.pop(iface, None)
                self._missed.pop(iface, None)

    def _remembered(self, iface: str) -> _Memo:
        now = self._clock.now()
        with self._lock:
            got = self._memo.get(iface)
            miss = self._missed.get(iface)
        if got is not None and timedelta(0) <= now - got.at < timedelta(seconds=MEMO_S):
            return got
        if miss is not None and timedelta(0) <= now - miss.at < timedelta(seconds=timeouts.LOCAL_READ):
            raise HostRefused(miss.refusal)
        try:
            params = self._host.params(iface)
            # общий ключ — один на сервер: пиры заводит сервер, и ключ у них один
            psk = self._host.psk()
            addrs = if_addrs(self._host.addrs(iface))
        except HostRefused as e:
            if e.refusal.code == "timeout":
                # отметка — когда отказ пришёл, а не когда вызов ушёл: вызов сам длился срок, и отметка «до
                # вызова» истекла бы в миг возврата
                with self._lock:
                    self._missed[iface] = _Miss(e.refusal, self._clock.now())
            raise
        fresh = _Memo(params=params, psk=psk, addrs=addrs, at=now)
        with self._lock:
            self._memo[iface] = fresh
            self._missed.pop(iface, None)
        return fresh

    def params(self, iface: str) -> Params:
        if self.lane(iface).role == "old":
            raise no_iface(iface)
        m = self._remembered(iface)
        port = m.params.port or self.declared()
        return Params(iface=IfName(iface), pub=WgKey(m.params.pub), psk=WgPriv(m.psk), port=port,
                      opts=tuple(Opt(key=o.key, value=o.value) for o in m.params.opts))

    # ── интерфейсы с подсетью и портом ───────────────────────────────────────

    def _fallback_subnet(self, lane: Lane) -> Net4:
        cidr = str(self._conf.get(SUBNET_CIDR) or "").strip() if lane.role == "main" else ""
        # основной, названный строкой, пока настройки её не догнали, иначе получил бы подсеть прежнего: сеть
        # настройки годится, только если в неё входит подсеть префикса полосы
        if cidr and SHAPES[Net4](cidr) and _covers(cidr, lane.prefix):
            return Net4(cidr)
        try:
            return Net4(str(ipaddress.IPv4Network(f"{lane.prefix}.0/24")))
        except ValueError:
            return Net4("0.0.0.0/32")

    def iface_strict(self, lane: Lane) -> Iface:
        """Строка интерфейса со слов службы хоста: параметры или адреса не прочитаны — её отказ как есть,
        подсети пользователей среди адресов нет — отказ `iface.addrs` вида `invalid`; ничего не подставляется.
        Строка собирается здесь же, а не общим с `iface` помощником: сторож данных отказов разбирает поток по
        именам файла, и общий помощник сводил бы в один поток имя полосы и имя из отказа `no_iface`."""
        if lane.role == "old":
            return self._old_row(lane)
        m = self._remembered(lane.name)
        subnet = user_subnet(m.addrs)
        if subnet is None:
            raise HostRefused(HostRefusal(op="iface.addrs", code="invalid", why="subnet"))
        return Iface(name=lane.name, role=lane.role, subnet=subnet, port=m.params.port,
                     declared=self.declared() if lane.role == "main" else None)

    def _old_row(self, lane: Lane) -> Iface:
        return Iface(name=lane.name, role=lane.role, subnet=self._fallback_subnet(lane), port=None, declared=None)

    def iface(self, lane: Lane) -> Iface:
        if lane.role == "old":
            return self._old_row(lane)
        port: Port | None = None
        subnet: Net4 | None = None
        try:
            m = self._remembered(lane.name)
            port = m.params.port
            subnet = user_subnet(m.addrs)
            with self._lock:
                self._unread.discard(lane.name)
        except HostRefused as e:
            with self._lock:
                first = lane.name not in self._unread
                self._unread.add(lane.name)
            if first:
                log.info("интерфейс %s: параметры не прочитаны: %s", lane.name, e)
        return Iface(name=lane.name, role=lane.role, subnet=subnet or self._fallback_subnet(lane), port=port,
                     declared=self.declared() if lane.role == "main" else None)

    def ifaces(self) -> list[Iface]:
        return [self.iface(x) for x in self.served()]

    def former(self) -> list[Iface]:
        return [self._old_row(x) for x in self.lanes() if x.role == "old"]


__all__ = ["NO_CONF", "Lane", "Lanes", "MEMO_S", "if_addrs", "no_conf", "no_iface", "values"]
