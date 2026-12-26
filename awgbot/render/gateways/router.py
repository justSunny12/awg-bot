"""router.py — слова «🛜 Настройка роутера»: подсеть и адрес шлюза, рецепт MikroTik или OpenWrt, требования.

По командам люди настраивают роутер: их текст — тот, что проверен в работе, правка — только вместе с проверкой на
роутере. Адрес шлюза или подсеть не узнаны — в командах заглушка, и строка над ними говорит какая и почему.

Команды — обычным сообщением под экраном: их копируют многострочным блоком кода, а в богатом сообщении такой блок не
встаёт ни по разметке, ни по высоте экрана.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.gateways import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

TITLE: Final = terms.ROUTER
STEP: Final = "Роутер"                   # шаг пути: полное имя с именем шлюза в строку не встаёт
LAN: Final = "Локальная сеть"
ADDR: Final = "Адрес шлюза"
PLACEHOLDER: Final = "АДРЕС_ШЛЮЗА"
NET_PLACEHOLDER: Final = "ПОДСЕТЬ"
UNKNOWN: Final = "неизвестен"
NO_NETS: Final = "не задана"
FIRST_ONLY: Final = "Подсетей несколько — VPN за шлюзом работает только для первой"
MIKROTIK: Final = "MikroTik"
OPENWRT: Final = "OpenWrt"
CURRENT: Final = "• "                     # нынешняя вкладка
NOTE: Final = ("весь трафик локальной сети, кроме самого шлюза и трафика внутри сети, — на адрес шлюза (policy-based "
               "routing);",
               "разрешён асимметричный путь: ответ от шлюза к устройству идёт мимо роутера — правило выше "
               "<code>drop invalid</code>;",
               "аппаратное ускорение (fasttrack, flow offloading) выключено;",
               "DHCP раздаёт адрес шлюза как DNS; у шлюза статический адрес;",
               "IPv6 в локальной сети выключен (RA/DHCPv6): резолвер шлюза AAAA не отдаёт, но IPv6-адрес от роутера увёл "
               "бы трафик мимо туннеля")


def code(value: str) -> str:
    return f"<code>{_e(value)}</code>"


def stub(reason: str, placeholder: str = PLACEHOLDER) -> str:
    """Значение не узнано: почему, и что в командах вместо него."""
    return f"{reason} — в командах {code(placeholder)}"


def tab(label: str, current: bool) -> str:
    return f"{CURRENT}{label}" if current else label


def mikrotik(net: str, addr: str) -> str:
    """Рецепт RouterOS 7; `net`, `addr` — простой текст (заглушка — тоже)."""
    n, a = _e(net), _e(addr)
    lines = ("/routing table add disabled=no fib name=antiblock",
             "/ip firewall mangle",
             f"add action=accept chain=prerouting comment=anti-loop src-address={a}",
             "add action=mark-routing chain=prerouting comment=all-LAN-via-gw \\",
             f"    new-routing-mark=antiblock passthrough=no src-address={n} dst-address=!{n}",
             f"/ip route add dst-address=0.0.0.0/0 gateway={a} routing-table=antiblock",
             "/ip firewall filter",
             f"add action=accept chain=forward comment=asym-via-gw src-address={n} dst-address=!{n}",
             f"/ip dhcp-server network set [find] dns-server={a}")
    return _recipe("MikroTik RouterOS 7", lines,
                   "Правило <code>asym-via-gw</code> — выше <code>drop invalid</code>; fasttrack выключить")


def openwrt(net: str, addr: str) -> str:
    n, a = _e(net), _e(addr)
    lines = ("echo '200 vpn' &gt;&gt; /etc/iproute2/rt_tables",
             f"ip route add default via {a} table vpn",
             f"ip rule add from {a} priority 100 lookup main",
             f"ip rule add from {n} to {n} priority 110 lookup main",
             f"ip rule add from {n} priority 120 lookup vpn",
             f"iptables -I FORWARD 1 -s {n} ! -d {n} -j ACCEPT",
             "uci set firewall.@defaults[0].flow_offloading_hw='0'",
             "uci set firewall.@defaults[0].flow_offloading='0'",
             f"uci add_list dhcp.lan.dhcp_option='6,{a}'",
             "uci commit")
    return _recipe("OpenWrt", lines,
                   "Порядок важен: сначала исключается сам шлюз, затем трафик внутри сети, потом всё остальное уходит на "
                   "шлюз. Чтобы правила пережили перезагрузку: <code>ip rule</code>/<code>ip route</code> — в "
                   "<code>/etc/rc.local</code>, <code>iptables</code> — в <code>/etc/firewall.user</code>")


def _recipe(title: str, lines: Sequence[str], after: str) -> str:
    """Обычное сообщение: заголовок, команды блоком кода (перевод строки — как есть) и что сделать вручную."""
    return f"<b>{title}</b>\n<pre>" + "\n".join(lines) + f"</pre>\n{after}"


def page(steps: Sequence[Step], rows: Sequence[tuple[str, str]], notes: Sequence[str], tabs: str) -> str:
    """Экран над командами: подсеть и адрес, что не так, вкладки, требования к роутеру."""
    return "".join([rich.path(*steps, Step(STEP)), rich.facts(rows), *(rich.para(_e(one)) for one in notes), tabs,
                    rich.quote(*NOTE, more=True)])


__all__ = ["ADDR", "CURRENT", "FIRST_ONLY", "LAN", "MIKROTIK", "NET_PLACEHOLDER", "NOTE", "NO_NETS", "OPENWRT",
           "PLACEHOLDER", "STEP", "TITLE", "UNKNOWN", "code", "mikrotik", "openwrt", "page", "stub", "tab"]
