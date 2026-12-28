"""router.py — слова команд роутеру: заголовок, что с ними делать, рецепт MikroTik или OpenWrt, требования.

По командам люди настраивают роутер: их текст — тот, что проверен в работе, правка — только вместе с проверкой на
роутере. Адрес шлюза или подсеть не узнаны — в командах заглушка, и строка над ними говорит, что подставить.

Команды — блоком кода в богатом сообщении: нажатием на телефоне он не копируется, но настраивают роутер с компьютера.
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
MIKROTIK: Final = "MikroTik"
OPENWRT: Final = "OpenWrt"
CURRENT: Final = "• "                     # нынешняя вкладка
NOTE: Final = ("весь трафик сети, кроме самого шлюза и внутреннего, — на шлюз;",
               "ответы шлюза идут мимо роутера: правило выше <code>drop invalid</code>;",
               "fasttrack и flow offloading выключены;",
               "адрес шлюза статический, DHCP раздаёт его как DNS;",
               "IPv6 в сети выключен, иначе трафик пойдёт мимо туннеля")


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
    return _recipe(lines,
                   "Команды — для RouterOS 7. Правило <code>asym-via-gw</code> — выше <code>drop invalid</code>; fasttrack выключить")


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
    return _recipe(lines,
                   "Порядок важен: сначала исключается сам шлюз, затем трафик внутри сети, потом всё остальное уходит на "
                   "шлюз. Чтобы правила пережили перезагрузку: <code>ip rule</code>/<code>ip route</code> — в "
                   "<code>/etc/rc.local</code>, <code>iptables</code> — в <code>/etc/firewall.user</code>")


def _recipe(lines: Sequence[str], after: str) -> str:
    """Команды блоком кода (перевод строки в нём — как есть) и что сделать вручную."""
    return "<pre>" + "\n".join(lines) + "</pre>" + rich.para(after)


def page(title: str, known: bool, notes: Sequence[str], tabs: str, recipe: str, answers: str, *, net: bool = True) -> str:
    """Команды одним экраном: заголовок, что с ними делать, оговорки, вкладки `tabs`, рецепт, требования к роутеру свёрнутой
    цитатой и ряд `answers`. `known` — адрес шлюза подставлен, `net` — подсеть; не узнано — сказано, что подставить."""
    stubs = [*([] if known else [f"{PLACEHOLDER} в локальной подсети роутера"]), *([] if net else [NET_PLACEHOLDER])]
    lead = COMMANDS + (f" (подставь {', '.join(stubs)})" if stubs else "") + ":"
    return "".join([rich.para(f"<b>{title}</b>"), rich.para(*map(_e, notes), lead), tabs, recipe, rich.quote(*NOTE, more=True),
                    answers])


__all__ = ["COMMANDS", "CURRENT", "FIRST_ONLY", "MIKROTIK", "NET_PLACEHOLDER", "NOTE", "OPENWRT", "PLACEHOLDER", "READY",
           "TITLE", "TITLE_ON", "UNDONE", "UNDONE_BEFORE", "mikrotik", "openwrt", "page", "tab"]
