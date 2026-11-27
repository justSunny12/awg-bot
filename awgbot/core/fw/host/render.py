"""render.py — текст таблицы файервола хоста `inet awg_bot_guard` по спецификации.

Текст — без времени и прочего шума: текст равен тексту ⇔ состояние равно
состоянию, этим живёт дешёвая сверка. Имена, проверка формы и части текста —
в `parts`.
"""
from __future__ import annotations

from awgbot.core.fw.host.parts import (
    FAMILY, NAME, PRIVATE4, SET_ALLOW4, SET_ALLOW6, SET_LINK_PEERS, SET_TUNNEL_ADMIN, SET_TUNNEL_NETS, SET_TUNNEL_SSH,
    SETS, TABLE, check, ifs, note_lines, ports, set_block, tunnel_ports,
)
from awgbot.core.fw.model import HostSpec

__all__ = ["FAMILY", "NAME", "SETS", "SET_TUNNEL_ADMIN", "SET_TUNNEL_NETS", "SET_TUNNEL_SSH", "TABLE", "render"]


# ── таблица ──────────────────────────────────────────────────────────────────

def render(spec: HostSpec) -> str:
    """Полный текст файла таблицы."""
    check(spec)
    p = spec.ssh_port
    head: list[str] = [
        "#!/usr/sbin/nft -f",
        "# awg-bot: единственная точка файервола хоста (таблица awg_bot_guard).",
        "# Файл генерирует бот — правки руками перезапишутся.",
        "# Управление — в боте: ⚙️ Настройки → 🛡 SSH-доступ",
        "# Вайтлист и порты — настройки файервола бота, устройства администратора — из БД.",
    ]
    nat_chain: list[str] = []
    if spec.nat and spec.tunnel_nets4:
        nat_chain = [
            "",
            "    chain postrouting {",
            "        type nat hook postrouting priority srcnat; policy accept;",
        ]
        rule = f"ip saddr @{SET_TUNNEL_NETS} masquerade"
        if spec.nat_exclude_ifs:
            rule = f"oifname != {ifs(spec.nat_exclude_ifs)} " + rule
        nat_chain.append("        " + rule)
        nat_chain.append("    }")
    if not spec.filter:
        # Форма только с NAT: фильтр выключен, но пользователям нужен выход наружу.
        # Фильтрующих цепочек нет вовсе — политика хоста остаётся его. Одно
        # исключение: транзит линк ↔ линк — только между линками слотов с
        # VPN-транзитом (связь подсетей — его часть); при открытой политике
        # хоста закрыть остальные пары можно только здесь.
        # Второе — частные адреса назначения не уходят к провайдеру (ниже).
        rules = _quarantine_forward(spec) + _wan_private_drop(spec)
        if spec.peer_link_block:
            links = ifs(spec.peer_link_block)
            if spec.peer_link_ifs:
                transit = ifs(spec.peer_link_ifs)
                rules += [f"        iifname {links} oifname {links} iifname != {transit} drop",
                          f"        iifname {links} oifname {links} oifname != {transit} drop"]
            else:
                rules.append(f"        iifname {links} oifname {links} drop")
        block: list[str] = []
        if rules:
            block = ["", "    chain forward {",
                     "        type filter hook forward priority filter; policy accept;",
                     *rules,
                     "    }"]
        # Цепочка input — всегда: вход по SSH из туннеля пускает только устройства администратора
        # и туннельные адреса списка и без фильтра (прочие порты хоста правило не трогает);
        # карантин сопряжения — тоже без фильтра: на сам сервер с линка только канал своей паре
        # адресов (у стороны сервера AllowedIPs = 0.0.0.0/0)
        block += ["", "    chain input {",
                  "        type filter hook input priority filter; policy accept;",
                  "        ct state established,related accept",
                  *_tunnel_ssh(spec),
                  *_quarantine_input(spec),
                  "    }"]
        out = head + [
            "# Форма NAT-only: фильтр входа выключен, вход снаружи не фильтруется: выход пользователей в интернет (NAT),"
            " SSH из туннеля — только устройствам администратора и туннельным адресам списка входа.",
            f"table {TABLE}",
            f"delete table {TABLE}",
            f"table {TABLE} {{",
            set_block(SET_TUNNEL_NETS, "ipv4_addr", spec.tunnel_nets4, True),
            set_block(SET_TUNNEL_ADMIN, "ipv4_addr", spec.tunnel_admin4, False),
            set_block(SET_TUNNEL_SSH, "ipv4_addr", spec.tunnel_ssh4, True),
        ] + nat_chain + block + ["}"]
        return "\n".join(out) + "\n"
    out = head + note_lines(spec) + [
        f"table {TABLE}",
        f"delete table {TABLE}",
        f"table {TABLE} {{",
        set_block(SET_ALLOW4, "ipv4_addr", spec.ssh_allow4, True),
        set_block(SET_ALLOW6, "ipv6_addr", spec.ssh_allow6, True),
        set_block(SET_TUNNEL_NETS, "ipv4_addr", spec.tunnel_nets4, True),
        set_block(SET_TUNNEL_ADMIN, "ipv4_addr", spec.tunnel_admin4, False),
        set_block(SET_TUNNEL_SSH, "ipv4_addr", spec.tunnel_ssh4, True),
        set_block(SET_LINK_PEERS, "ipv4_addr", spec.link_peers4, False),
        "",
        "    chain input {",
        "        type filter hook input priority filter; policy drop;",
        "        ct state established,related accept",
        "        ct state invalid drop",
        '        iifname "lo" accept',
        *_quarantine_input(spec),
        "        ip protocol icmp accept",
        "        meta l4proto ipv6-icmp accept",
    ]
    if spec.udp_ports:
        out.append(f"        udp dport {ports(spec.udp_ports)} accept")
    if spec.admin_dns4:
        # резолвер администратора: имена локальных сетей шлюзов — только его
        # устройствам; правило раньше общего «:53 из туннеля», иначе то пустило бы всех
        out.append(f"        ip daddr {spec.admin_dns4} udp dport 53 ip saddr @{SET_TUNNEL_ADMIN} accept")
        out.append(f"        ip daddr {spec.admin_dns4} tcp dport 53 ip saddr @{SET_TUNNEL_ADMIN} accept")
        out.append(f"        ip daddr {spec.admin_dns4} drop")
    if spec.tunnel_nets4:
        out.append(f"        ip saddr @{SET_TUNNEL_NETS} udp dport 53 accept")
        out.append(f"        ip saddr @{SET_TUNNEL_NETS} tcp dport 53 accept")
    if spec.link_peers4 and spec.link_channel_port and spec.link_ifs:
        # Канал сервер ↔ шлюз: вход только с адреса шлюза в своём линке И только
        # из интерфейса линка: адрес снаружи подделать можно, а пакет, пришедший
        # с публичного интерфейса, линком быть не может. Пользователям туннеля
        # сюда хода нет — их подсеть в другом наборе.
        chan = [int(spec.link_channel_port), *[int(x) for x in spec.link_channel_extra]]
        out.append(f"        iifname {ifs(spec.link_ifs)} ip saddr @{SET_LINK_PEERS} "
                   f"tcp dport {ports(chan)} accept")
    if spec.open_tcp:
        out.append(f"        tcp dport {ports(spec.open_tcp)} accept")
    if spec.open_udp:
        out.append(f"        udp dport {ports(spec.open_udp)} accept")
    out.append("")
    out += _tunnel_ssh(spec)
    if spec.ssh_open:
        out.append(f"        tcp dport {p} accept")
    else:
        out.append(f"        tcp dport {p} ip saddr @{SET_ALLOW4} accept")
        out.append(f"        tcp dport {p} ip6 saddr @{SET_ALLOW6} accept")
        out.append(f"        tcp dport {p} drop")
    out.append("    }")
    if spec.own_forward:
        out += [
            "",
            "    chain forward {",
            "        type filter hook forward priority filter; policy drop;",
            *_quarantine_forward(spec),
            "        ct state established,related accept",
            "        ct state invalid drop",
        ]
        if spec.admin_dns4:
            # адрес резолвера администратора — только локальный: пропади он с хоста,
            # запрос его устройства не уходит маршрутом по умолчанию к провайдеру
            out.append(f"        ip daddr {spec.admin_dns4} drop")
        out += _wan_private_drop(spec)
        if spec.peer_link_ifs:
            # линк ↔ линк: связь подсетей между слотами с VPN-транзитом;
            # что именно едет, ограничивает AllowedIPs на стороне шлюза
            links = ifs(spec.peer_link_ifs)
            out.append(f"        iifname {links} oifname {links} accept")
        if spec.tunnel_ifs:
            # пир → пир: только устройствам с полным доступом; остальным
            # пользователям друг до друга пути нет
            tun = ifs(spec.tunnel_ifs)
            out.append(f"        iifname {tun} oifname {tun} ip saddr @{SET_TUNNEL_ADMIN} accept")
            out.append(f"        iifname {tun} oifname {tun} drop")
        if spec.tunnel_nets4:
            if spec.lan_space4:
                # адреса в туннеле локальных сетей шлюзов — только устройствам с
                # полным доступом; второй рубеж после шлюза. Назначение — исходное
                # (ct original): к этому хуку адрес уже переведён в настоящий
                out.append(f"        ip saddr @{SET_TUNNEL_NETS} ip saddr != @{SET_TUNNEL_ADMIN} "
                           f"ct original ip daddr {spec.lan_space4} drop")
            out.append(f"        ip saddr @{SET_TUNNEL_NETS} accept")
            out.append(f"        ip daddr @{SET_TUNNEL_NETS} accept")
        out.append("    }")
    out += nat_chain
    out.append("}")
    return "\n".join(out) + "\n"


def _tunnel_ssh(spec: HostSpec) -> list[str]:
    """Вход по SSH из туннеля — в обеих формах таблицы: к портам правила из подсетей туннеля
    пускаются только устройства администратора и туннельные адреса списка входа, прочее из
    туннеля — отказ. Фильтр входа и его список это множество только расширяют: список снаружи
    стоит после. Подсетей туннеля нет — правила нет."""
    if not spec.tunnel_nets4:
        return []
    p = ports(tunnel_ports(spec))
    return [f"        tcp dport {p} ip saddr @{SET_TUNNEL_ADMIN} accept",
            f"        tcp dport {p} ip saddr @{SET_TUNNEL_SSH} accept",
            f"        tcp dport {p} ip saddr @{SET_TUNNEL_NETS} drop"]


def _quarantine_input(spec: HostSpec) -> list[str]:
    """Линк сопряжения до верного кода: на сервер с него — только канал на адрес
    сервера в этом линке (правило канала ниже держит и адрес шлюза), прочее — drop."""
    if not spec.quarantine_ifs:
        return []
    q = ifs(spec.quarantine_ifs)
    chan = [int(spec.link_channel_port), *[int(x) for x in spec.link_channel_extra]] if spec.link_channel_port else []
    out = []
    if chan:
        # каждый линк — своей паре адресов: шлюз этого линка к адресу сервера
        # этого линка, а не любой адрес шлюзов на любой локальный адрес
        for pair in spec.quarantine_pairs:
            out.append(f'        iifname "{pair.link}" ip saddr {pair.gw} ip daddr {pair.vps} tcp dport {ports(chan)} accept')
    out.append(f"        iifname {q} drop")
    return out


def _quarantine_forward(spec: HostSpec) -> list[str]:
    """Пересылки с линка сопряжения и на него нет вовсе — раньше любых
    разрешений транзита и связи подсетей."""
    if not spec.quarantine_ifs:
        return []
    q = ifs(spec.quarantine_ifs)
    return [f"        iifname {q} drop", f"        oifname {q} drop"]


def _wan_private_drop(spec: HostSpec) -> list[str]:
    """Частные адреса назначения (RFC 1918, с ними и пространство адресов в
    туннеле) не уходят во внешний интерфейс — ни у кого. Без правила такой
    пакет шёл бы маршрутом по умолчанию к провайдеру: адрес в туннеле в окно,
    когда таблицы адресов в туннеле нет (перезагрузка до старта, адреса
    выключены, у слотов нет подсетей), и старые закладки на настоящие адреса
    сетей шлюзов. Только из интерфейсов AWG сервера и линков: проходящий
    трафик хоста не из туннеля не задет."""
    src = list(dict.fromkeys([*spec.tunnel_ifs, *spec.link_ifs]))
    if not spec.wan_ifs or not src:
        return []
    nets = "{ " + ", ".join(PRIVATE4) + " }"
    return [f"        iifname {ifs(src)} oifname {ifs(spec.wan_ifs)} ip daddr {nets} drop"]
