"""router.py — слова команд роутеру: заголовок, что с ними делать, рецепты MikroTik и OpenWRT — каждый под своим катом.

По командам люди настраивают роутер: рецепт делает всё сам, пояснений рядом нет, — и меняется только вместе с проверкой на
настоящем роутере (RouterOS 7; OpenWrt 21.02 и новее, с перезагрузкой). Что в каждом:

- весь трафик локальной сети, кроме самого шлюза и трафика внутри сети, — на адрес шлюза;
- разрешён путь, где ответ шлюза устройству идёт мимо роутера: правило выше отбраковки `invalid`;
- выключено ускорение (fasttrack, flow offloading): оно вело бы трафик мимо этих правил;
- адрес шлюза закреплён в DHCP и раздаётся как DNS;
- IPv6 в локальной сети не раздаётся: иначе трафик пошёл бы мимо туннеля.

Адрес шлюза или подсеть не узнаны — в командах заглушка, и строка над ними говорит, что подставить. Нажатием на телефоне
блок кода богатого сообщения не копируется: роутер настраивают с компьютера.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e

TITLE_ON: Final = "Теперь настроим роутер"     # сразу после включения режима
TITLE: Final = "Настроим роутер"
COMMANDS: Final = "Готовые команды для терминала"
READY: Final = "✅ Готово"
UNDONE: Final = "VPN за шлюзом выключен"           # «Отмена» сразу после включения
UNDONE_BEFORE: Final = "Уже выключен"
PLACEHOLDER: Final = "АДРЕС_ШЛЮЗА"
NET_PLACEHOLDER: Final = "ПОДСЕТЬ"
FIRST_ONLY: Final = "Подсетей несколько — VPN за шлюзом работает только для первой"
MIKROTIK: Final = "MikroTik (RouterOS 7)"
OPENWRT: Final = "OpenWRT"


def mikrotik(net: str, addr: str) -> str:
    """Рецепт RouterOS 7 простым текстом; `net`, `addr` — или заглушки. Прочих сетей роутера (гостевой) не касается: DHCP и
    IPv6 — только у этой подсети и её интерфейса."""
    lan = f"[/ip address get [:pick [/ip address find network={net.split('/')[0]}] 0] interface]"
    return "\n".join((
        "/routing table add disabled=no fib name=antiblock",
        f"/ip route add dst-address=0.0.0.0/0 gateway={addr} routing-table=antiblock",
        f"/ip firewall mangle add action=accept chain=prerouting comment=anti-loop src-address={addr}",
        "/ip firewall mangle add action=mark-routing chain=prerouting comment=all-LAN-via-gw new-routing-mark=antiblock "
        f"passthrough=no src-address={net} dst-address=!{net}",
        "/ip firewall filter disable [find action=fasttrack-connection]",
        f"/ip firewall filter add action=accept chain=forward comment=asym-via-gw src-address={net} dst-address=!{net}",
        "/ip firewall filter move [find comment=asym-via-gw] destination=[:pick [find chain=forward dynamic=no] 0]",
        f"/ip dhcp-server lease make-static [find address={addr} dynamic=yes]",
        f"/ip dhcp-server network set [find address={net}] dns-server={addr}",
        f"/ipv6 address set [find dynamic=no interface={lan}] advertise=no",
        f"/ipv6 dhcp-server disable [find interface={lan}]"))


def openwrt(net: str, addr: str) -> str:
    """Рецепт OpenWrt простым текстом: свои разделы uci — с именами, повтор их не множит."""
    return "\n".join((
        "echo '200 vpn' >> /etc/iproute2/rt_tables",
        "for o in \\",
        f"  network.gw=route network.gw.interface=lan network.gw.target=0.0.0.0/0 network.gw.gateway={addr} network.gw.table=vpn \\",
        f"  network.gw1=rule network.gw1.src={addr}/32 network.gw1.priority=100 network.gw1.lookup=main \\",
        f"  network.gw2=rule network.gw2.src={net} network.gw2.dest={net} network.gw2.priority=110 network.gw2.lookup=main \\",
        f"  network.gw3=rule network.gw3.src={net} network.gw3.priority=120 network.gw3.lookup=vpn \\",
        f"  firewall.gw=rule firewall.gw.name=asym-via-gw firewall.gw.src=lan firewall.gw.dest=lan firewall.gw.src_ip={net} "
        "firewall.gw.proto=all firewall.gw.target=ACCEPT \\",
        "  firewall.@defaults[0].drop_invalid=0 firewall.@defaults[0].flow_offloading=0 "
        "firewall.@defaults[0].flow_offloading_hw=0 \\",
        f"  dhcp.gw=host dhcp.gw.ip={addr} dhcp.gw.mac=$(awk '$1==\"{addr}\"{{print $4}}' /proc/net/arp) dhcp.lan.ra=disabled "
        "dhcp.lan.dhcpv6=disabled",
        "do uci set $o; done",
        f"uci add_list dhcp.lan.dhcp_option=6,{addr}",
        "uci commit",
        "reload_config"))


def code(recipe: str) -> str:
    """Рецепт блоком кода: перевод строки в нём — как есть."""
    return f"<pre>{_e(recipe)}</pre>"


def page(title: str, net: str, addr: str, notes: Sequence[str], answers: str) -> str:
    """Экран: заголовок, оговорки, рецепты под своими катами и ряд `answers`; `net`, `addr` не узнаны — пусто: сказано, что
    подставить."""
    stubs = [*([] if addr else [f"{PLACEHOLDER} в локальной подсети роутера"]), *([] if net else [NET_PLACEHOLDER])]
    lead = COMMANDS + (f" (подставь {', '.join(stubs)})" if stubs else "") + ":"
    n, a = net or NET_PLACEHOLDER, addr or PLACEHOLDER
    return "".join([rich.para(f"<b>{title}</b>"), rich.para(*map(_e, notes), lead), rich.fold(MIKROTIK, code(mikrotik(n, a))),
                    rich.fold(OPENWRT, code(openwrt(n, a))), answers])


__all__ = ["COMMANDS", "FIRST_ONLY", "MIKROTIK", "NET_PLACEHOLDER", "OPENWRT", "PLACEHOLDER", "READY", "TITLE", "TITLE_ON",
           "UNDONE", "UNDONE_BEFORE", "code", "mikrotik", "openwrt", "page"]
