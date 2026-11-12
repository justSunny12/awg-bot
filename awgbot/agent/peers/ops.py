"""ops.py — исполнение договора модуля peers: сверка ядра с базой.

Своих таблиц у модуля нет: устройства — у модуля устройств, счёт пропаж — у
хранилища счётчиков устройства, конфиги интерфейсов и блокировки — у службы
хоста. Соседи, которые ещё не переехали, приходят узкими портами; отказ службы
хоста порт отдаёт исключением `Refused` с её ответом — модуль решает, что
это значит для сверки («не знаю», «только наложить»), и пишет строку журнала.

Замков модуль не заводит: мутации интерфейса упорядочивает тот же замок, что
и у прежнего слоя, — он живёт рядом с исполнением службы хоста.
"""
from __future__ import annotations

import logging
from typing import Final, Protocol

from awgbot.agent.access.model import DeviceId
from awgbot.agent.devices.model import Removed, Wires
from awgbot.agent.peers.api import Following, Misses
from awgbot.agent.peers.model import Swept, Unknown
from awgbot.proto.types import Addr4, IfName, WgKey

# строки журнала — под прежним именем: переезд кода в модуль журнал службы не меняет
log = logging.getLogger("awgbot.services")


class Refused(Exception):
    """Служба хоста не выполнила просьбу порта; текст — её ответ."""


class Devices(Protocol):
    """Устройства — порт к модулю устройств (подмножество его договора)."""

    def wire(self) -> Wires:
        """Все устройства, какими их знает ядро, двойники тоже."""

    def lost(self, device: DeviceId) -> Removed:
        """Пира в ядре больше нет — убрать запись, ядро не трогая."""

    def quarantine(self, public_key: WgKey, preshared_key: WgKey, address: Addr4,
                   iface: IfName) -> DeviceId | None:
        """Чужой пир — на служебный профиль; `None` — адрес ещё занят (или запись
        не принята): пир попадёт сюда следующей сверкой."""


class Ifaces(Protocol):
    """Конфиги интерфейсов — порт к службе хоста."""

    def names(self) -> list[IfName]:
        """Интерфейсы, которые сверка обходит: те, на которых стоят устройства,
        и интерфейс переезда, пока он задан."""

    def peers(self, iface: IfName) -> dict[WgKey, Addr4]:
        """Пиры-устройства конфига интерфейса: ключ → адрес. Не прочитан — `Refused`."""

    def psk(self) -> WgKey:
        """Общий ключ сервера для пира, заведённого не сервером. Не прочитан — `Refused`."""


class Gate(Protocol):
    """Блокировки адресов в ядре — порт к службе хоста; отказ — `Refused`."""

    def blocked(self) -> set[Addr4]:
        """Адреса, закрытые в ядре."""

    def counts(self) -> dict[Addr4, int]:
        """Сколько раз закрыт каждый адрес."""

    def close(self, address: Addr4) -> None:
        """Закрыть адрес."""

    def open(self, address: Addr4) -> None:
        """Снять все блокировки адреса."""


class Peers:
    def __init__(self, *, devices: Devices, misses: Misses, following: Following, ifaces: Ifaces, gate: Gate,
                 threshold: int) -> None:
        """`threshold` — сколько сверок подряд пир должен отсутствовать, чтобы
        запись устройства убралась."""
        self._devices: Final = devices
        self._misses: Final = misses
        self._following: Final = following
        self._ifaces: Final = ifaces
        self._gate: Final = gate
        self._threshold: Final = threshold

    def sweep(self) -> Swept:
        """Порядок проходов значим. Пропавшие разбираются первыми, неизвестные
        заводятся после: адрес устройства уникален, а «первый свободный» адрес
        любой сторонний инструмент выдаст по тому же правилу, что и мы. Сняли
        пир, следом завели новый — он получит освободившийся адрес, которым в
        базе ещё владеет уходящая запись. В обратном порядке заведение падало
        бы на уникальности до прохода по пропавшим, то есть запись-держатель
        адреса не удалялась бы никогда: сверка встаёт колом насовсем.

        Сверка идёт по своему интерфейсу у каждого устройства. Пока интерфейс
        был один, хватало одного конфига; с двумя одиночное чтение объявило бы
        «пропавшими» всех, кто живёт на соседнем, и через порог сверок их записи
        убрались бы сами — молча и необратимо.

        Нечитаемый конфиг (интерфейс задан, но лежит; файл ещё не создан)
        пропускается целиком, счёт пропаж по нему не трогается: отсутствие
        конфига — это «не знаю», а не «пиров нет», и копить по нему пропажи
        значит готовить то же удаление, только медленнее."""
        if self._following.following():
            # следование: устройства решает второй сервер — пропавший пир не
            # убирает запись, неизвестный не заводится (это решения; база их и не примет)
            return Swept(gone=[], unknown=[], unread=[])
        wires = {w.public_key: w for w in self._devices.wire()}

        # Интерфейс запоминается ВМЕСТЕ с пиром: карантинная запись обязана
        # знать, где её пир живёт, иначе снимать его пойдут не с того конфига.
        live: dict[WgKey, tuple[Addr4, IfName]] = {}
        readable: set[IfName] = set()
        unread: list[IfName] = []
        for name in self._ifaces.names():
            try:
                peers = self._ifaces.peers(name)
            except Refused as e:
                log.warning("reconcile_peers: конфиг %s не прочитан, пропускаю: %s", name, e)
                if name not in unread:
                    unread.append(name)
                continue
            readable.add(name)
            for pub, ip in peers.items():
                live[pub] = (ip, name)
        try:
            psk = self._ifaces.psk()
        except Refused:
            psk = WgKey("")

        gone: list[Removed] = []
        for pub, w in wires.items():
            if w.iface not in readable:
                continue                                  # конфиг не прочли — не судим
            if pub in live:
                self._misses.reset(w.device)
                continue
            if self._misses.bump(w.device) < self._threshold:
                continue
            # снять осиротевшую блокировку: без пира она закрыла бы БУДУЩЕГО
            # владельца этого адреса (адреса выдаются повторно)
            if w.blocked:
                try:
                    self._gate.open(w.address)
                except Refused:
                    pass
            gone.append(self._devices.lost(w.device))

        unknown: list[Unknown] = []
        for pub, (ip, iface) in live.items():
            if pub in wires:
                continue
            device = self._devices.quarantine(pub, psk, ip, iface)
            if device is None:
                continue
            unknown.append(Unknown(device=device, address=ip, iface=iface))
        return Swept(gone=gone, unknown=unknown, unread=unread)

    def blocks_sync(self, prune: bool = False) -> int:
        """Ядро читается одним вызовом. Блокировки исполняет служба хоста
        набором адресов: дублей в нём не бывает (ветка сведения дублей осталась
        от правил iptables и не срабатывает), а расхождение ядра с принятым
        списком служба хоста возвращает сама. Разовый отказ при разблокировке
        без `prune` держал бы продлённого до перезапуска — потому такты зовут с
        ним. Устройства в слотах шлюзов не трогаются."""
        try:
            present = self._gate.blocked()
        except Refused:
            present = set()
            prune = False                                 # не с чем сверять — только наложить
        try:
            counts = self._gate.counts()
        except Refused:
            counts = {}
        fixed = 0
        wires: Wires | None = None
        held = self._following.blocks()
        # в следовании — блокировки держателя данных, а не устаревшей базы
        if held is not None:
            wanted = list(held)
        else:
            wires = self._devices.wire()
            wanted = [w.address for w in wires if w.blocked]
        for address in wanted:
            if counts.get(address, 0) > 1:
                try:                                      # снять все экземпляры и наложить один
                    self._gate.open(address)
                    self._gate.close(address)
                    fixed += 1
                    log.warning("reconcile_blocks: дубли DROP %s (%d) сведены к одному", address, counts[address])
                except Refused as e:
                    log.warning("reconcile_blocks: дубли DROP %s не сведены: %s", address, e)
                continue
            if address in present:
                continue
            try:
                self._gate.close(address)
                fixed += 1
            except Refused as e:
                log.warning("reconcile_blocks: DROP %s не наложен: %s", address, e)
        if prune:
            blocked = set(wanted)
            for w in wires if wires is not None else self._devices.wire():
                if w.address in present and w.address not in blocked and not w.gateway:
                    try:
                        self._gate.open(w.address)
                        fixed += 1
                        log.warning("reconcile_blocks: лишний DROP %s снят", w.address)
                    except Refused as e:
                        log.warning("reconcile_blocks: лишний DROP %s не снят: %s", w.address, e)
        return fixed
