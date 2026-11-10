"""nft.py — таблица защиты и наборы: чтение, синхронизация динамических наборов, таблица локальной сети.

Таблицы шлюза читает и наборы с динамикой правит core (`fw.gw_*`): здесь — прежний
вид ответов для агента (словари) и перевод отказов в `GwGuardError`."""
from __future__ import annotations

import ipaddress
from typing import Callable, Optional, TypeVar

from awgbot.common import config
from awgbot.infra import gwguard as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде
from awgbot.proto.errors import RemoteError

# Гостевой экземпляр (резерв) к core хоста не ходит — у него нет и таблиц шлюза: эта
# сторона только у роли шлюза. Ветка гостя — в каждой функции, раньше обращения к core
GUEST_REFUSED = "гостевой экземпляр таблицами шлюза не управляет"

T = TypeVar("T")


def _core(what: str, call: Callable[[], T]) -> T:
    """Вызов core; отказ — `GwGuardError` словами кода."""
    try:
        return call()
    except RemoteError as e:
        why = e.data.get("why")
        if e.name == "busy":                       # замок обвязки у другого прогона: вызывающие узнают по слову
            raise pkg.GwGuardLater(f"обвязка занята другим прогоном ({why or 'script'})") from None
        text = f"{what}: core отказал ({e.name}{', ' + str(why) if why else ''})"
        if e.data.get("tail"):
            text += f" — {e.data.get('cmd')}: {e.data.get('tail')}"
        if e.name == "unavailable" and why in ("absent", "connect", "unsent"):
            raise pkg.GwGuardLater(text) from None  # core не запущен: вызов до него не дошёл
        raise pkg.GwGuardError(text) from None
    except ValueError as e:                        # аргумент не по договору — до core не дошёл
        raise pkg.GwGuardError(f"{what}: {e}") from None


def _fw():
    from awgbot.infra import coreclient
    return coreclient.fw()


def table_info() -> Optional[dict]:
    """{'sets': {имя: set(str)}, 'chains': set(имя), 'masq_ifaces': set(str),
    'router_masq': set(str), 'ssh_ports': {цепочка: порт}} или None — таблицы
    нет. masq_ifaces — в какие интерфейсы стоит masquerade (по oifname);
    router_masq — к каким адресам стоит маскарад соседей (`ip saddr
    @peer_nets4 ip daddr <роутер> masquerade`); ssh_ports — какой tcp dport
    держат правила про SSH (tunnel_in: сервер по линку; input: переход на
    ssh_in). Один вопрос core."""
    if config.GUEST:
        return None
    t = _core("таблица защиты шлюза", lambda: _fw().gw_table())
    if not t.present:
        return None
    return {"sets": {s.name: set(s.elems) for s in t.sets}, "chains": set(t.chains),
            "masq_ifaces": set(t.masq_ifaces), "router_masq": set(t.router_masq),
            "ssh_ports": {p.chain: int(p.port) for p in t.ssh_ports}}


def iptables_forward_policy() -> Optional[str]:
    """Политика чужой цепочки ip filter FORWARD: accept в нашей таблице не
    отменяет drop в ней (чужой файервол, включивший ip_forward)."""
    if config.GUEST:
        return None
    try:
        return _core("цепочка FORWARD", lambda: _fw().gw_forward()).policy
    except pkg.GwGuardError:
        return None


def set_sync(name: str, desired: set[str], info: dict | None = None) -> bool:
    """Привести живой набор таблицы к desired одной транзакцией (у core).
    Нет расхождения — ядро не трогается. Возвращает, менял ли. Таблицы или
    набора нет — False (старая обвязка). `info` — прежний снимок таблицы, core
    читает сам."""
    if config.GUEST:
        raise pkg.GwGuardError(GUEST_REFUSED)
    try:
        return bool(_core(f"набор {name}", lambda: _fw().gw_set_put(name, tuple(sorted(str(e) for e in desired)))))
    except pkg.GwGuardError as e:
        if "invalid, absent" in str(e):
            return False
        raise


def collapse(entries) -> list[str]:
    """Схлопнуть пересекающиеся и смежные подсети: nft отвергает пересечения
    в наборе с flags interval («conflicting intervals») — и в транзакции, и в
    файле при загрузке. Не-адреса (имена) пропускаются."""
    nets = []
    for e in entries:
        try:
            nets.append(ipaddress.ip_network(str(e), strict=False))
        except ValueError:
            continue
    return [pkg._norm_elem(str(n)) for n in ipaddress.collapse_addresses(nets)]


def overlaps(entry: str, others) -> str:
    """Чем из others пересекается entry (первое найденное), пусто — ничем.
    Для отказа «уже покрыт подсетью …» до записи в файл."""
    try:
        net = ipaddress.ip_network(str(entry), strict=False)
    except ValueError:
        return ""
    for o in others:
        try:
            on = ipaddress.ip_network(str(o), strict=False)
        except ValueError:
            continue
        if net.overlaps(on):
            return str(o)
    return ""


def lan_table_info() -> Optional[dict]:
    """{'sets': {имя: число элементов}, 'chains': set, 'lan_pkts': int, 'dns_pkts': int}
    или None — таблицы нет. lan_pkts — счётчик «из локальной сети наружу»
    (первое правило со счётчиком в prerouting), dns_pkts — «DNS с роутера»
    (input). Терсный ответ: без элементов наборов — lan_vpn4 растёт без конца,
    выгружать его каждые три минуты ради двух счётчиков незачем; число
    элементов поэтому всегда 0, счёты — из lists.status."""
    if config.GUEST:
        return None
    t = _core("таблица локальной сети", lambda: _fw().gw_lan_table())
    if not t.present:
        return None
    return {"sets": {c.name: int(c.count) for c in t.sets}, "chains": set(t.chains),
            "lan_pkts": int(t.lan_pkts), "dns_pkts": int(t.dns_pkts)}


def forward_accepts() -> set[str] | None:
    """Интерфейсы, для которых в чужой ip filter FORWARD стоят наши ACCEPT
    (раздел 3a скрипта обвязки: с меткой `-m comment --comment awg-bot`, у
    прежних выпусков — без неё). Пусто — ничего нет; None — не прочиталось
    (core или iptables не ответили): «не узнать» — не «разрешений нет»."""
    if config.GUEST:
        return set()
    try:
        return set(_core("цепочка FORWARD", lambda: _fw().gw_forward()).accepts)
    except pkg.GwGuardError:
        return None
