"""_subnet.py — подсеть второго интерфейса: годна ли названная человеком и какую взять самому.

Годится только частная /24 (10/8, 172.16/12, 192.168/16): публичная подсеть пользователей увела бы в туннель чужие
адреса интернета, а 127/8 и 224/4 — вовсе не адреса устройств. Занятость — пересечением сетей любых масок, а не
равенством трёх октетов: линк /30, локальная сеть /16 за шлюзом и адрес резолвера /32 лежат внутри /24 или накрывают
её, и равенство префиксов их не видело. Занятым считается всё, куда сервер уже ведёт адреса: подсети интерфейсов AWG
(с прежним основным, пока его строка стоит) и строки `Address` всех конфигов каталога (интерфейсы сервера, линки
шлюзов, заявки сопряжения); адреса прочих интерфейсов самого хоста с их масками (внутренняя сеть провайдера, мост
контейнеров; /32 на внешнем — тоже), кроме loopback; локальные сети за шлюзами — как их знает сервер (подсети слота)
и как их назвал шлюз в снимке (подсети обвязки и его адрес в локальной сети); адрес резолвера администратора;
пространство адресов в туннеле, куда переводятся локальные сети шлюзов (его служебная /16 — место резолвера
администратора и перехвата DNS). Подсеть внутри пространства выключила бы его целиком (`slots.lan_space`).

Адреса хоста — со слов ядра (`iface.addrs_all`); маршрутов здесь нет: маршрут по умолчанию накрывает всё и занятым
не считается, а сеть, куда хост ходит не по умолчанию, видна адресом его интерфейса в ней.

Чтения не узнанного не прощают: отказ источника (служба хоста не прочитала конфиги каталога или адреса
интерфейсов) — отказ подготовки как есть, и для названной подсети, и для своей: проверка без источника пропустила бы
занятую.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Final, Iterable

from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import failed, main, prefix_of
from awgbot.agent.migration.model import PRIVATE, SUBNET, TAKEN, TakenBy
from awgbot.agent.peers.model import Head
from awgbot.agent.wire.gwchan.snapshot import Snapshot

Net = ipaddress.IPv4Network

PRIVATE_NETS: Final = tuple(Net(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
STEPS: Final = 9                                       # кандидатов «следующая после основной» по второму октету
_PREFIX: Final = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})")
_SPLIT: Final = re.compile(r"[\s,]+")
_SIZE: Final = 256                                      # адресов в /24
_LOOPBACK: Final = Net("127.0.0.0/8")


@dataclass(frozen=True)
class Taken:
    """Занятая сеть и чем: `name` — имя интерфейса (`iface`, линк без слота) или шлюза (`link`, `lan`), `slot` —
    номер слота (`None` — не слот)."""
    net: Net
    by: TakenBy
    name: str | None = None
    slot: int | None = None


def net_of(prefix: str) -> Net | None:
    """«10.8.2» → 10.8.2.0/24; не три октета до 255 — `None`. Октеты числами: «010» — это 10, а не отказ."""
    m = _PREFIX.fullmatch(prefix)
    if m is None:
        return None
    a, b, d = (int(x) for x in m.groups())
    if max(a, b, d) > 255:
        return None
    return Net(((a << 24) | (b << 16) | (d << 8), 24))


def _net(text: str) -> Net | None:
    """Сеть строки `Address`, подсети или адреса (без длины — /32); не разобрать — `None`."""
    try:
        return ipaddress.IPv4Interface(text.strip()).network
    except ValueError:
        return None


def private(net: Net) -> bool:
    return any(net.subnet_of(p) for p in PRIVATE_NETS)


def _said(snap: Snapshot | None) -> list[str]:
    """Локальные сети, которые назвал шлюз: подсети обвязки и его адрес в локальной сети."""
    if snap is None:
        return []
    raw = (snap.bundle or {}).get("lan_subnets", "")
    return [*(n for n in _SPLIT.split(raw) if n), *([snap.lan_addr] if snap.lan_addr else [])]


def taken(c: Ctx, heads: list[Head]) -> list[Taken]:
    """Всё занятое, от точного к общему: интерфейсы и конфиги, прочие интерфейсы хоста, локальные сети шлюзов,
    резолвер, пространство.
    Подсеть прежнего основного занята, пока его строка стоит, и после гашения: конфиг ушёл из каталога, а записи на
    нём ещё не сняты."""
    slots = c.slots.list()
    by_link = {str(s.link): s for s in slots}
    out: list[Taken] = []
    for h in heads:
        s = by_link.get(str(h.name))
        for a in h.addrs:
            net = _net(str(a))
            if net is None:
                continue
            if s is not None:
                out.append(Taken(net, "link", s.name, int(s.id)))
            else:
                out.append(Taken(net, "link" if h.joining else "iface", h.name))
    for i in [*c.peers.ifaces(), *c.peers.former()]:
        net = _net(str(i.subnet))
        if net is not None:
            out.append(Taken(net, "iface", i.name))
    out += _host(c, {str(h.name) for h in heads} | {str(t.name) for t in out})
    for s in slots:
        for n in [*(str(x) for x in s.lan_subnets), *_said(c.slots.snapshot(s.id))]:
            net = _net(n)
            if net is not None:
                out.append(Taken(net, "lan", s.name, int(s.id)))
    out.append(Taken(Net(f"{c.resolver.admin_addr()}/32"), "resolver"))
    space = c.slots.lan_space()
    if space is not None:
        net = _net(str(space))
        if net is not None:
            out.append(Taken(net, "space"))
    return out


def _host(c: Ctx, named: set[str]) -> list[Taken]:
    """Адреса интерфейсов хоста с их масками — кроме loopback и интерфейсов AWG и линков: у тех уже названо
    точное имя занявшего."""
    out: list[Taken] = []
    for link in c.host.addrs():
        if str(link.name) in named or str(link.name) == "lo":
            continue
        for a in link.addrs:
            net = _net(str(a))
            if net is not None and not net.subnet_of(_LOOPBACK):
                out.append(Taken(net, "host", link.name))
    return out


def _free(net: Net, used: Iterable[Net]) -> bool:
    return private(net) and not any(net.overlaps(u) for u in used)


def named(c: Ctx, heads: list[Head], prefix: str) -> str:
    """Названная подсеть, если годна и свободна; иначе — отказ `subnet` с причиной (`model.SubnetWhy`)."""
    net = net_of(prefix)
    if net is None or not private(net):
        raise failed(SUBNET, subnet=PRIVATE)
    hit = next((t for t in taken(c, heads) if t.net.overlaps(net)), None)
    if hit is not None:
        raise failed(SUBNET, subnet=TAKEN, by=hit.by, name=hit.name, slot=hit.slot)
    return prefix_of(str(net))


def _scan(lo: int, hi: int, used: list[Net]) -> Net | None:
    """Первая свободная /24 в [lo, hi) — адреса числами, кратными 256. Занятое перескакивается целиком: иначе
    локальная сеть /8 за шлюзом стоила бы 65536 сверок."""
    at = lo
    while at < hi:
        cand = Net((at, 24))
        hit = next((u for u in used if cand.overlaps(u)), None)
        if hit is None:
            return cand
        after = int(hit.broadcast_address) + 1
        at = max(at + _SIZE, (after + _SIZE - 1) // _SIZE * _SIZE)
    return None


def _wide(start: Net, used: list[Net]) -> Net | None:
    """Перебор всех частных диапазонов: диапазон основной подсети — от следующей за ней по кругу, затем прочие."""
    home = next((p for p in PRIVATE_NETS if start.subnet_of(p)), None)
    spans: list[tuple[int, int]] = []
    if home is not None:
        lo, hi, at = int(home.network_address), int(home.broadcast_address) + 1, int(start.network_address)
        spans += [(at + _SIZE, hi), (lo, at)]
    spans += [(int(p.network_address), int(p.broadcast_address) + 1) for p in PRIVATE_NETS if p != home]
    return next((n for n in (_scan(lo, hi, used) for lo, hi in spans) if n is not None), None)


def free(c: Ctx, heads: list[Head]) -> str:
    """Своя подсеть агента: следующая после основной по второму октету (как прежде), не нашлась — первая свободная
    частная /24; основная не по форме или свободной нет — пусто."""
    start = net_of(prefix_of(str(main(c).subnet)))
    if start is None:
        return ""
    used = [t.net for t in taken(c, heads)]
    a, b, d = (int(x) for x in prefix_of(str(start)).split("."))
    for step in range(1, STEPS + 1):
        if b + step > 255:
            break
        cand = Net(((a << 24) | ((b + step) << 16) | (d << 8), 24))
        if _free(cand, used):
            return prefix_of(str(cand))
    got = _wide(start, used)
    return "" if got is None else prefix_of(str(got))


__all__ = ["PRIVATE_NETS", "Taken", "free", "named", "net_of", "private", "taken"]
