"""_lan.py — локальные подсети слота (разбор пачки) и политика слотов."""
from __future__ import annotations

import ipaddress
import re
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.link._ports import log

if TYPE_CHECKING:
    from awgbot.agent.slots.mark.ops import Mark

LAN_SUBNETS_MAX = 64                       # подсетей на слот — как _MAX_SUBNETS документа на шлюзе
PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def set_lan_subnets(m: Mark, slot_id: int, raw: str) -> dict[str, Any]:
    """Разбор пачки подсетей: IPv4, частная, /16–/30, вне служебного
    пространства адресов в туннеле, не пересекается с другой подсетью
    списка ни сама, ни адресом в туннеле, не подсеть пользователей, не подсеть
    линка. Возвращает {'kept': [...], 'rejected': [(строка, причина)],
    'twins': [(настоящая, в туннеле)]}. Пусто или «—» — убрать все.
    Подсети других шлюзов не задевают: снаружи шлюза сеть видна по
    адресам в туннеле, и одинаковые подсети за разными шлюзами не спорят."""
    lan, rows = m.p.lan, m.p.rows
    gw = m.p.h.gw_slot(slot_id)
    text = (raw or "").strip()
    if gw.lan_mode and (not text or text in ("-", "—")):
        # без подсети скрипт обвязки не найдёт свой интерфейс — бандл ушёл бы в отказ
        raise ServiceError("включён VPN-транзит: сначала выключи его, потом убирай подсети")
    kept: list[str] = []
    rejected: list[tuple[str, str]] = []
    space = lan.space()
    if text and text not in ("-", "—"):
        for tok in re.split(r"[\s,;]+", text):
            if not tok:
                continue
            if len(kept) >= LAN_SUBNETS_MAX:
                # тот же предел, что проверка документа на шлюзе (gwcfg/check.py)
                rejected.append((tok, f"у шлюза не больше {LAN_SUBNETS_MAX} подсетей"))
                continue
            try:
                net = ipaddress.ip_network(tok, strict=False)
            except ValueError:
                rejected.append((tok, "не похоже на подсеть"))
                continue
            if net.version != 4:
                rejected.append((tok, "только IPv4"))
                continue
            if not any(net.subnet_of(p) for p in PRIVATE_NETS):  # type: ignore[arg-type]
                # публичным адресам в локальной сети не место, и документ шлюза
                # их не примет. Ровно три частных диапазона: is_private считает
                # частными и служебные (198.18/15, 192.0.2/24).
                rejected.append((tok, "нужна частная подсеть: 10.0.0.0/8, 172.16.0.0/12 или 192.168.0.0/16"))
                continue
            if lan.too_wide(net):
                # на шлюз в туннеле приходится /16: шире двойник не влезет
                rejected.append((tok, "шире /16: в туннеле на шлюз приходится /16, сузь подсеть"))
                continue
            if net.prefixlen > 30:
                rejected.append((tok, "это один адрес, а нужна подсеть"))
                continue
            if lan.in_space(net, space):
                # на шлюзе её адреса совпали бы с адресами соседей в его AllowedIPs
                rejected.append((tok, f"в служебном пространстве сервера AWG ({space}): выбери другую подсеть"))
                continue
            if any(net.overlaps(ipaddress.ip_network(k)) for k in kept):
                # на шлюзе своя сеть одна: nft отвергает пересечения внутри
                # interval-набора, обвязка не приняла бы такие LAN_SUBNETS
                rejected.append((tok, "пересекается с другой подсетью в списке"))
                continue
            other = lan.twin_clash(gw.id, net, kept, space)
            if other:
                rejected.append((tok, lan_clash_reason(m, gw.id, net, other, space)))
                continue
            if any(net.overlaps(ipaddress.ip_network(s, strict=False))
                   for s, _i in m.p.setup.client_subnets()):
                # подсеть пользователей — в AllowedIPs линка и tunnel_nets4 каждого
                # шлюза, аплинк шлюза — адрес из неё: адресный план сервера
                rejected.append((tok, "это подсеть профилей VPN"))
                continue
            if any(net.overlaps(ipaddress.ip_network(g.link_cidr, strict=False))
                   for g in rows.gateways()):
                rejected.append((tok, "это подсеть линка"))
                continue
            if str(net) not in kept:
                kept.append(str(net))
        if not kept:
            # ни одной годной подсети — прежние не трогаем: иначе опечатка
            # стирала бы список и обходила запрет при VPN-транзите
            why = "; ".join(f"{raw[:40]} — {reason}" for raw, reason in rejected[:3])
            raise ServiceError(f"не принято: {why}")
    rows.gateway_update(gw.id, lan_subnets=kept)
    m.p.nb.channel_touch()                              # LAN_SUBNETS — шлюзу сразу
    try:
        m.p.h.lan_map_ensure()                          # адреса в туннеле: убранные — прочь, новые — в таблицу
    except Exception as e:                            # noqa: BLE001
        log.warning("gateway_set_lan_subnets: адреса в туннеле не доведены: %s", e)
    return {"kept": kept, "rejected": rejected, "twins": m.p.h.lan_twins(rows.gateway(gw.id))}


def lan_clash_reason(m: Mark, slot_id: int, net: Any, other: str, space: Any) -> str:
    """П4: адреса в туннеле двух подсетей одного шлюза пересеклись бы."""
    lan = m.p.lan
    a, b = lan.twin_net(slot_id, net, space), lan.twin_net(slot_id, other, space)
    if a == b:
        how = f"у обеих {a}"
    elif a.subnet_of(b):
        how = f"{a} внутри {b}"
    else:
        how = f"{b} внутри {a}"
    return (f"в туннеле пересеклась бы с {other} ({how}): адреса в туннеле подсетей одного "
            "шлюза не должны пересекаться")


def slots_policy(m: Mark) -> list[tuple[int, str]]:
    """[(слот, интерфейс)] для ensure_policy: таблица и правило каждого
    слота, MSS-кламп в его линк. Подсети сюда не идут — в сеть шлюза ведёт
    адрес в туннеле (lan_map_ensure)."""
    return [(g.id, g.link_if) for g in m.p.h.rt_slots()]


def ensure_policy(m: Mark) -> None:
    active = m.p.h.active_gateway()
    if active is None:
        m.p.host.ensure_policy()
        return
    m.p.host.ensure_policy(active.link_if, m.slots_policy())
