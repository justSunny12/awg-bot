"""space.py — адреса в туннеле для локальных сетей шлюзов: пространство, префикс слота, адрес подсети в туннеле,
проверки пространства. Чистые функции: хоста и базы не читают.

Пространство (`app.routing.lan_space`, по умолчанию 10.240.0.0/12) делится на шестнадцать /16: слоты 1–15 и
последняя — служебные адреса сервера (резолвер администратора, адрес перехвата DNS). У подсети S слота N — адрес
в туннеле той же длины:

    префикс слота  P(N)    = начало пространства + (N − 1) · 65536, /16
    подсеть        T(N, S) = P(N) | (адрес сети S & 0.0.255.255)

Две последние цифры адреса сохраняются: 192.168.1.10 за слотом 1 — 10.240.1.10. Схема зависит только от номера
слота: добавление и снятие соседей адресов слота не двигает, и она совпадает со схемой шлюзов (шлюз переводит
адреса обратно той же формулой). Пределы: слоты 1–15; подсеть не шире /16; адреса в туннеле подсетей одного
слота не пересекаются (с вложенностью: 192.168.0.0/22 и 10.0.2.0/24 дают 10.240.0.0/22 ⊃ 10.240.2.0/24);
подсеть не внутри пространства.
"""
from __future__ import annotations

import ipaddress
from typing import Final, Iterable, Literal

DEFAULT_SPACE: Final = "10.240.0.0/12"
SPACE_PREFIXLEN: Final = 12
SLOT_PREFIXLEN: Final = 16              # на слот в туннеле — /16: шире подсеть не влезет
MAX_SLOTS: Final = 15                   # шестнадцатая /16 пространства — служебная
_HOST_MASK: Final = 0xFFFF              # хостовая часть /16 — она и переносится в адрес в туннеле
# частные диапазоны — те же, что пускают правила AllowedIPs шлюза и проверка документа конфигурации
PRIVATE: Final = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
# где может лежать пространство (частная /12): 192.168/16 его не вместит
SPACE_RANGES: Final = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12"))

Net = ipaddress.IPv4Network
Problem = Literal["format", "users", "links", "service", "mark"]
VIRTUAL_SLOTS: Final = (29, 30)          # метки зондов пары серверов и запасной зоны — те же биты `1 << номер`


def parse_space(raw: object) -> tuple[Net, bool]:
    """(пространство, годится ли настройка). Пусто — умолчание, годится; годится только частная /12 без хостовых
    битов (10/8 или 172.16/12); иначе — умолчание и «не годится»."""
    default = ipaddress.IPv4Network(DEFAULT_SPACE)
    text = str(raw or "").strip()
    if not text:
        return default, True
    try:
        net = ipaddress.IPv4Network(text)
    except ValueError:
        return default, False
    if net.prefixlen != SPACE_PREFIXLEN or not any(net.subnet_of(n) for n in SPACE_RANGES):
        return default, False
    return net, True


def service_net(space: Net) -> Net:
    """Служебная /16 — последняя в пространстве (по умолчанию 10.255.0.0/16)."""
    return list(space.subnets(new_prefix=SLOT_PREFIXLEN))[-1]


def slot_prefix(slot: int, space: Net) -> Net:
    """P(N) — /16 слота. Номер вне 1..MAX_SLOTS — `ValueError`."""
    n = int(slot)
    if not 1 <= n <= MAX_SLOTS:
        raise ValueError(f"слот {n}: адреса в туннеле есть только у слотов 1–{MAX_SLOTS}")
    base = int(space.network_address) + (n - 1) * (_HOST_MASK + 1)
    return ipaddress.IPv4Network((base, SLOT_PREFIXLEN))


def net_of(raw: object) -> Net:
    """Подсеть из строки (биты хоста отбрасываются); не IPv4-сеть — `ValueError`."""
    got = ipaddress.ip_network(str(raw).strip(), strict=False)
    if not isinstance(got, ipaddress.IPv4Network):
        raise ValueError("не IPv4")
    return got


def too_wide(net: Net) -> bool:
    """Подсеть шире /16 — на слот в туннеле приходится /16, не влезет."""
    return net.prefixlen < SLOT_PREFIXLEN


def twin_net(slot: int, net: Net, space: Net) -> Net:
    """T(N, S) — подсеть в туннеле той же длины. Слот вне пределов или подсеть шире /16 — `ValueError`."""
    if too_wide(net):
        raise ValueError(f"{net} шире /{SLOT_PREFIXLEN}")
    p = slot_prefix(slot, space)
    return ipaddress.IPv4Network((int(p.network_address) | (int(net.network_address) & _HOST_MASK), net.prefixlen))


def in_space(net: Net, space: Net) -> bool:
    """Подсеть задевает пространство — на шлюзе её адреса совпали бы с адресами соседей в его AllowedIPs."""
    return net.overlaps(space)


def twin_clash(slot: int, net: Net, others: Iterable[Net], space: Net) -> Net | None:
    """Первая из `others`, чей адрес в туннеле пересекается (в том числе вложенностью) с адресом `net` в том же
    слоте; нет — `None`. Подсети шире /16 и слоты вне пределов — мимо: у них адреса в туннеле нет."""
    try:
        t = twin_net(slot, net, space)
    except ValueError:
        return None
    for o in others:
        try:
            if t.overlaps(twin_net(slot, o, space)):
                return o
        except ValueError:
            continue
    return None


def problem(space: Net, fine: bool, users: Iterable[str], links: Iterable[str],
            addrs: Iterable[str]) -> Problem | None:
    """Почему пространство нельзя включить (`None` — можно), по порядку: настройка не годится; пересекается с
    подсетями пользователей (вместе с подсетью окна переезда); с подсетями линков; служебный адрес сервера
    (резолвер администратора, перехват DNS) внутри пространства, но вне его служебной /16. Нечитаемые входы —
    мимо."""
    if not fine:
        return "format"
    for kind, nets in (("users", users), ("links", links)):
        for raw in nets:
            try:
                if net_of(raw).overlaps(space):
                    return "users" if kind == "users" else "links"
            except ValueError:
                continue
    svc = service_net(space)
    for raw in addrs:
        try:
            a = ipaddress.IPv4Address(str(raw).strip())
        except ValueError:
            continue
        if a in space and a not in svc:
            return "service"
    return None


def mark_clash(mark: int, slots: Iterable[int]) -> bool:
    """Метка условной маршрутизации задевает бит метки слота (`1 << номер`; у слотов сверх таблицы адресов метки
    нет) или виртуального слота: пакет к адресу в туннеле ушёл бы не в тот линк."""
    bits = 0
    for n in slots:
        if 1 <= int(n) <= MAX_SLOTS:
            bits |= 1 << int(n)
    for n in VIRTUAL_SLOTS:
        bits |= 1 << n
    return bool(int(mark) & bits)


def private(net: Net) -> bool:
    """В одном из трёх частных диапазонов (не `is_private`: тот считает частными и служебные 198.18/15,
    192.0.2/24 — публичным адресам в локальной сети не место, и документ шлюза их не примет)."""
    return any(net.subnet_of(p) for p in PRIVATE)


__all__ = ["DEFAULT_SPACE", "MAX_SLOTS", "PRIVATE", "Problem", "SLOT_PREFIXLEN", "SPACE_RANGES", "VIRTUAL_SLOTS",
           "in_space", "mark_clash", "net_of", "parse_space", "private", "problem", "service_net", "slot_prefix",
           "too_wide", "twin_clash", "twin_net"]
