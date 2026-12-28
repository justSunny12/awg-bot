"""router.py — слова команд роутеру: заголовок, что с ними делать, рецепт MikroTik или OpenWrt, требования.

По командам люди настраивают роутер: их текст — тот, что проверен в работе, правка — только вместе с проверкой на
роутере. Адрес шлюза или подсеть не узнаны — в командах заглушка, и строка над ними говорит, что подставить.

Команды — обычным сообщением: их копируют многострочным блоком кода, а в богатом сообщении такой блок не
встаёт ни по разметке, ни по высоте экрана.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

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
NOTE: Final = ("весь трафик локальной сети, кроме самого шлюза и трафика внутри сети, — на адрес шлюза (policy-based "
               "routing);",
               "разрешён асимметричный путь: ответ от шлюза к устройству идёт мимо роутера — правило выше "
               "<code>drop invalid</code>;",
               "аппаратное ускорение (fasttrack, flow offloading) выключено;",
               "DHCP раздаёт адрес шлюза как DNS; у шлюза статический адрес;",
               "IPv6 в локальной сети выключен (RA/DHCPv6): резолвер шлюза AAAA не отдаёт, но IPv6-адрес от роутера увёл "
               "бы трафик мимо туннеля")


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


def page(title: str, known: bool, notes: Sequence[str], recipe: str, *, net: bool = True) -> str:
    """Команды одним обычным сообщением: заголовок, что с ними делать, оговорки, рецепт и требования к роутеру свёрнутой
    цитатой. `known` — адрес шлюза подставлен, `net` — подсеть; не узнано — сказано, что подставить."""
    stubs = [*([] if known else [f"{PLACEHOLDER} в локальной подсети роутера"]), *([] if net else [NET_PLACEHOLDER])]
    lead = COMMANDS + (f" (подставь {', '.join(stubs)})" if stubs else "") + ":"
    return "\n\n".join([f"<b>{title}</b>", "\n".join([*map(_e, notes), lead]), recipe,
                        "<blockquote expandable>" + "\n".join(NOTE) + "</blockquote>"])


__all__ = ["COMMANDS", "CURRENT", "FIRST_ONLY", "MIKROTIK", "NET_PLACEHOLDER", "NOTE", "OPENWRT", "PLACEHOLDER", "READY",
           "TITLE", "TITLE_ON", "UNDONE", "UNDONE_BEFORE", "mikrotik", "openwrt", "page", "tab"]
