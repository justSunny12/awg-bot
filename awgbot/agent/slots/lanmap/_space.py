"""_space.py — адреса в туннеле для локальных сетей шлюзов: почему выключены
(пространство, метка), записи таблицы `inet awg_lan_map` из слотов, пары для
экранов, перевод адресов в записях SMB.

Адреса в туннеле — доступ устройств администратора и соседних сетей к локальным
сетям шлюзов, а не РФ-доступ: ни выключатель РФ-доступа (app.routing.enabled),
ни его рубильник (хук маркировки) их не выключают — они действуют, пока у
слотов есть подсети (решение 12.10.2026)."""
from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from awgbot.agent.slots.lanmap.ops import LanMap

LANMAP_TEXT_KEY = "lanmap_text"                 # текст последней поставленной таблицы
LANMAP_ERROR_KEY = "lanmap_error"               # таблица не поставилась: причина (карточка, preflight)


def lan_off(m: LanMap, slots: Any = None) -> tuple[str, str]:
    """(причина, ключ conf, которым её чинить), почему адреса в туннеле
    выключены целиком; ("", "") — включены. Служебное пространство
    задевает подсети пользователей (с подсетью переезда) или /30 линков, либо
    резолвер админа или адрес перехвата DNS стоят внутри него вне служебной
    /16 (routing.lan_space); или метка РФ-доступа задевает биты меток
    слотов (routing.fwmark) — пакет ушёл бы не в тот линк. Линки — и из
    настроек слотов, и заведённые в БД."""
    lan, host, setup = m.p.lan, m.p.host, m.p.setup
    slots = m.p.rows.gateways() if slots is None else list(slots)   # уже загруженные — без второго запроса
    clients = [net for net, _iface in setup.client_subnets()]
    links = list(setup.link_cidrs())
    for gw in slots:
        if gw.link_cidr and gw.link_cidr not in links:
            links.append(gw.link_cidr)
    why = lan.space_problem(lan.space(), clients, links, host.admin_dns_addr(), host.dns_intercept_addr())
    if why:
        return why, "routing.lan_space"
    mark = int(setup.fwmark())
    bits = 0
    for gw in slots:
        if 1 <= int(gw.id) <= lan.max_slots():
            bits |= host.slot_mark(gw.id)
    bits |= host.slot_mark(29) | host.slot_mark(30)   # виртуальные слоты: «шлюзы второго» и запасной зоны
    if mark & bits:
        return f"метка РФ-доступа 0x{mark:x} задевает биты меток слотов 0x{bits:x}", "routing.fwmark"
    return "", ""


def lan_split(m: LanMap, gw: Any) -> tuple[list[tuple[str, str]], list[dict[str, Any]]]:
    """([(настоящая, двойник)], [отброшенные]) подсетей слота по порядку
    списка. Отброшенные — данные до 3.3.0, которые ввод теперь не примет:
    подсеть в служебном пространстве (kind «space»), шире /16 («wide»),
    двойник пересекается с двойником прежней подсети слота («clash» —
    видна только первая)."""
    lan = m.p.lan
    kept: list[tuple[str, str]] = []
    issues: list[dict[str, Any]] = []
    sid = int(gw.id)
    for raw in gw.lan_subnets or []:
        try:
            net = ipaddress.IPv4Network(str(raw), strict=False)
        except ValueError:
            continue
        if sid > lan.max_slots():
            continue
        if lan.too_wide(net):
            issues.append({"kind": "wide", "net": str(net)})
            continue
        if lan.in_space(net):
            issues.append({"kind": "space", "net": str(net), "space": str(lan.space())})
            continue
        other = lan.twin_clash(sid, net, [r for r, _t in kept])
        if other:
            issues.append({"kind": "clash", "net": str(net), "twin": str(lan.twin_net(sid, net)),
                           "other": other, "other_twin": str(lan.twin_net(sid, other))})
            continue
        kept.append((str(net), str(lan.twin_net(sid, net))))
    return kept, issues


def entries(m: LanMap) -> list[Any]:
    """Записи таблицы по всем слотам с подсетями: [Entry(слот, линк,
    настоящая, двойник)]. Пространство неисправно — пусто: половина
    пространства хуже, чем ни одного."""
    if m.space_problem():
        return []
    out = []
    for gw in m.p.rows.gateways():
        for real, twin in m.split(gw)[0]:
            out.append(m.p.host.lanmap_entry(int(gw.id), gw.link_if, real, twin))
    return out


def twins(m: LanMap, gw: Any, slots: Any = None) -> list[tuple[str, str]]:
    """[(настоящая, в туннеле)] подсетей слота, которые стоят в таблице —
    для экранов и роли канала; пространство неисправно — пусто. slots —
    уже загруженные слоты: пространство проверяется по ним."""
    if gw is None or m.p.h.lan_off(slots)[0]:
        return []
    return m.split(gw)[0]


def space_card(m: LanMap, gw: Any) -> dict[str, Any]:
    """Для карточки слота: {'problem': почему адреса в туннеле выключены
    или '', 'key': ключ conf для починки, 'error': отказ установки
    таблицы или '', 'issues': отброшенные подсети слота}. У отброшенной
    подсети шире /16 или в пространстве, накрывающей префикс соседа, —
    'blocks_link': на шлюзе она пересеклась бы с его AllowedIPs, и конфиг
    линка не соберётся, пока её не сменят."""
    problem, key = m.p.h.lan_off()
    error = m.store.get(LANMAP_ERROR_KEY) or ""
    if problem or gw is None:
        return {"problem": problem, "key": key, "error": "", "issues": []}
    issues = m.split(gw)[1]
    peers = [ipaddress.IPv4Network(p) for p in m.p.h.gateway_peer_nets(gw.id)]
    for it in issues:
        if it["kind"] in ("space", "wide"):
            net = ipaddress.IPv4Network(it["net"])
            it["blocks_link"] = any(net.overlaps(p) for p in peers)
    return {"problem": "", "key": "", "error": error, "issues": issues}


def items_twinned(m: LanMap, gw: Any, items: Any) -> list[dict[str, Any]]:
    """Записи SMB слота (настоящие адреса его сети, после чистки) — с
    адресами в туннеле; адрес вне подсетей таблицы — запись не идёт."""
    pairs = [(ipaddress.IPv4Network(r), t) for r, t in m.p.h.lan_twins(gw)]
    out: list[dict[str, Any]] = []
    for it in items or []:
        try:
            a = ipaddress.IPv4Address(str(it.get("a", "")).strip())
        except ValueError:
            continue
        if any(a in real for real, _t in pairs):
            out.append({**it, "a": str(m.p.lan.twin_addr(gw.id, a))})
    return out
