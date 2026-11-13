"""_lan.py — локальные подсети слота (разбор пачки) и политика слотов."""
from __future__ import annotations

import ipaddress
import re
from typing import TYPE_CHECKING, Any, NamedTuple

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.acts.model import LAN_SUBNETS_MAX
from awgbot.agent.slots.link._ports import log

if TYPE_CHECKING:
    from awgbot.agent.slots.mark.ops import Mark

__all__ = ["LAN_SUBNETS_MAX", "PRIVATE_NETS", "Refusal", "blank", "clash_words", "ensure_policy", "none_kept", "reason",
           "set_lan_subnets", "slots_policy", "sort_out", "write"]

PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


class Refusal(NamedTuple):
    """Подсеть, которую разбор не взял: как её прислали, код причины и с чем она столкнулась."""
    raw: str
    why: str
    other: str = ""
    twin: str = ""
    other_twin: str = ""


def reason(r: Refusal) -> str:
    """Причина словами — те, что прежний слой отдавал экрану и в отказе «не принято: …»."""
    words = {
        "many": f"у шлюза не больше {LAN_SUBNETS_MAX} подсетей",
        "format": "не похоже на подсеть",
        "ipv6": "только IPv4",
        "public": "нужна частная подсеть: 10.0.0.0/8, 172.16.0.0/12 или 192.168.0.0/16",
        "wide": "шире /16: в туннеле на шлюз приходится /16, сузь подсеть",
        "host": "это один адрес, а нужна подсеть",
        "reserved": f"в служебном пространстве сервера AWG ({r.other}): выбери другую подсеть",
        "overlap": "пересекается с другой подсетью в списке",
        "users": "это подсеть профилей VPN",
        "link": "это подсеть линка",
    }
    if r.why == "twin":
        return clash_words(r.other, r.twin, r.other_twin)
    return words[r.why]


def clash_words(other: str, a_net: str, b_net: str) -> str:
    """П4: адреса в туннеле двух подсетей одного шлюза пересеклись бы (`a_net` — новой, `b_net` — той)."""
    a, b = ipaddress.ip_network(a_net), ipaddress.ip_network(b_net)
    if a == b:
        how = f"у обеих {a}"
    elif a.subnet_of(b):  # type: ignore[arg-type]
        how = f"{a} внутри {b}"
    else:
        how = f"{b} внутри {a}"
    return (f"в туннеле пересеклась бы с {other} ({how}): адреса в туннеле подсетей одного "
            "шлюза не должны пересекаться")


def sort_out(m: Mark, gw: Any, text: str) -> tuple[list[str], list[Refusal]]:
    """Разбор пачки подсетей: IPv4, частная, /16–/30, вне служебного
    пространства адресов в туннеле, не пересекается с другой подсетью
    списка ни сама, ни адресом в туннеле, не подсеть пользователей, не подсеть
    линка. (взятые, отказы). Подсети других шлюзов не задевают: снаружи шлюза
    сеть видна по адресам в туннеле, и одинаковые подсети за разными шлюзами
    не спорят."""
    lan, rows = m.p.lan, m.p.rows
    kept: list[str] = []
    rejected: list[Refusal] = []
    space = lan.space()
    for tok in re.split(r"[\s,;]+", text):
        if not tok:
            continue
        if len(kept) >= LAN_SUBNETS_MAX:
            # тот же предел, что проверка документа на шлюзе (gwcfg/check.py)
            rejected.append(Refusal(tok, "many"))
            continue
        try:
            net = ipaddress.ip_network(tok, strict=False)
        except ValueError:
            rejected.append(Refusal(tok, "format"))
            continue
        if net.version != 4:
            rejected.append(Refusal(tok, "ipv6"))
            continue
        if not any(net.subnet_of(p) for p in PRIVATE_NETS):  # type: ignore[arg-type]
            # публичным адресам в локальной сети не место, и документ шлюза
            # их не примет. Ровно три частных диапазона: is_private считает
            # частными и служебные (198.18/15, 192.0.2/24).
            rejected.append(Refusal(tok, "public"))
            continue
        if lan.too_wide(net):
            # на шлюз в туннеле приходится /16: шире двойник не влезет
            rejected.append(Refusal(tok, "wide"))
            continue
        if net.prefixlen > 30:
            rejected.append(Refusal(tok, "host"))
            continue
        if lan.in_space(net, space):
            # на шлюзе её адреса совпали бы с адресами соседей в его AllowedIPs
            rejected.append(Refusal(tok, "reserved", other=str(space)))
            continue
        if any(net.overlaps(ipaddress.ip_network(k)) for k in kept):
            # на шлюзе своя сеть одна: nft отвергает пересечения внутри
            # interval-набора, обвязка не приняла бы такие LAN_SUBNETS
            rejected.append(Refusal(tok, "overlap"))
            continue
        other = lan.twin_clash(gw.id, net, kept, space)
        if other:
            rejected.append(Refusal(tok, "twin", other=str(other), twin=str(lan.twin_net(gw.id, net, space)),
                                    other_twin=str(lan.twin_net(gw.id, other, space))))
            continue
        if any(net.overlaps(ipaddress.ip_network(s, strict=False))
               for s, _i in m.p.setup.client_subnets()):
            # подсеть пользователей — в AllowedIPs линка и tunnel_nets4 каждого
            # шлюза, аплинк шлюза — адрес из неё: адресный план сервера
            rejected.append(Refusal(tok, "users"))
            continue
        if any(net.overlaps(ipaddress.ip_network(g.link_cidr, strict=False))
               for g in rows.gateways()):
            rejected.append(Refusal(tok, "link"))
            continue
        if str(net) not in kept:
            kept.append(str(net))
    return kept, rejected


def blank(text: str) -> bool:
    """Пусто или «—» — убрать все подсети."""
    return not text or text in ("-", "—")


def write(m: Mark, gw: Any, kept: list[str]) -> list[tuple[str, str]]:
    """Подсети слота — в строку слота и шлюзу сразу; адреса в туннеле — за ними. Ответ — подсети и
    их адреса в туннеле после записи."""
    rows = m.p.rows
    rows.gateway_update(gw.id, lan_subnets=kept)
    m.p.nb.channel_touch()                              # LAN_SUBNETS — шлюзу сразу
    try:
        m.p.h.lan_map_ensure()                          # адреса в туннеле: убранные — прочь, новые — в таблицу
    except Exception as e:                            # noqa: BLE001
        log.warning("gateway_set_lan_subnets: адреса в туннеле не доведены: %s", e)
    return list(m.p.h.lan_twins(rows.gateway(gw.id)))


def none_kept(rejected: list[Refusal]) -> str:
    """Отказ «ни одной годной подсети» словами: первые три отказа."""
    why = "; ".join(f"{r.raw[:40]} — {reason(r)}" for r in rejected[:3])
    return f"не принято: {why}"


def set_lan_subnets(m: Mark, slot_id: int, raw: str) -> dict[str, Any]:
    """Разбор пачки подсетей (`sort_out`) и запись. Возвращает {'kept': [...],
    'rejected': [(строка, причина)], 'twins': [(настоящая, в туннеле)]}. Пусто
    или «—» — убрать все."""
    gw = m.p.h.gw_slot(slot_id)
    text = (raw or "").strip()
    if gw.lan_mode and blank(text):
        # без подсети скрипт обвязки не найдёт свой интерфейс — бандл ушёл бы в отказ
        raise ServiceError("включён VPN-транзит: сначала выключи его, потом убирай подсети")
    kept: list[str] = []
    rejected: list[Refusal] = []
    if not blank(text):
        kept, rejected = sort_out(m, gw, text)
        if not kept:
            # ни одной годной подсети — прежние не трогаем: иначе опечатка
            # стирала бы список и обходила запрет при VPN-транзите
            raise ServiceError(none_kept(rejected))
    twins = write(m, gw, kept)
    return {"kept": kept, "rejected": [(r.raw, reason(r)) for r in rejected], "twins": twins}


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
