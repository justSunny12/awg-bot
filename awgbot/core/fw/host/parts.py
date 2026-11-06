"""parts.py — из чего собирается текст таблицы файервола хоста: имена, наборы,
проверка формы спецификации и мелкие части текста.

Форма значений проверяется у текста (`check`): спецификацию собирают не здесь,
и строка не по форме стала бы в тексте правилом.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Final, Sequence

from awgbot.core.fw.model import HostSpec

FAMILY: Final = "inet"
NAME: Final = "awg_bot_guard"
TABLE: Final = f"{FAMILY} {NAME}"

SET_ALLOW4: Final = "ssh_allow4"
SET_ALLOW6: Final = "ssh_allow6"
SET_TUNNEL_NETS: Final = "tunnel_nets4"
SET_TUNNEL_ADMIN: Final = "admin4"
SET_LINK_PEERS: Final = "link_peers4"          # адреса шлюзов в линках: им и только им открыт порт канала
SET_TG_POOL: Final = "tg_pool4"                # пул адресов Telegram: только с них порт вебхука уходит в зону
SET_TG_SEEN: Final = "tg_seen4"                # SYN на порт вебхука вне пула: адрес → число (обучение пула)
SET_TG_OUT: Final = "tg_out4"                  # набор Telegram для выхода агентов шлюзов из зоны
SETS: Final = (SET_ALLOW4, SET_ALLOW6, SET_TUNNEL_NETS, SET_TUNNEL_ADMIN, SET_LINK_PEERS, SET_TG_POOL, SET_TG_SEEN,
               SET_TG_OUT)
DEFAULT_TG_POOL: Final = ("149.154.160.0/20", "91.108.4.0/22")
TG_OUT4: Final = ("91.108.4.0/22", "91.108.8.0/22", "91.108.12.0/22", "91.108.16.0/22", "91.108.20.0/22",
                  "91.108.56.0/22", "149.154.160.0/20", "185.76.151.0/24")
# Частные адреса (RFC 1918): из туннеля к провайдеру они не уходят.
PRIVATE4: Final = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
RFP_PRIVATE4: Final = (*PRIVATE4, "100.64.0.0/10", "169.254.0.0/16")
NOTE_MARK: Final = "# ssh_allow: "             # строка-комментарий файла: имя вайтлиста и его адреса

_IF: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")
_HOSTNAME: Final = re.compile(r"[A-Za-z0-9.-]{1,253}")


# ── форма ────────────────────────────────────────────────────────────────────

def _net(text: object, version: int | None = None) -> bool:
    if not isinstance(text, str) or "%" in text:
        return False                               # зона IPv6 допускает любые знаки — в текст таблицы не идёт
    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError:
        return False
    return (version is None or net.version == version) and str(net) in (text, text + ("/32" if net.version == 4 else "/128"))


def _addr4(text: object) -> bool:
    if not isinstance(text, str):
        return False
    try:
        return str(ipaddress.IPv4Address(text)) == text
    except ValueError:
        return False


def _port(value: object, zero: bool = False) -> bool:
    return type(value) is int and (0 if zero else 1) <= value <= 65535


def check(spec: HostSpec) -> None:
    """Спецификация по форме, иначе `ValueError` с именем поля. Проверяется всё,
    что идёт в текст: имена интерфейсов, адреса, подсети, порты, имена вайтлиста."""
    def need(ok: bool, field: str) -> None:
        if not ok:
            raise ValueError(f"спецификация файервола не по форме: {field}")

    for field in ("tunnel_ifs", "nat_exclude_ifs", "peer_link_ifs", "peer_link_block", "link_ifs", "wan_ifs",
                  "quarantine_ifs"):
        need(all(isinstance(i, str) and _IF.fullmatch(i) for i in getattr(spec, field)), field)
    for field in ("pair_if", "guest_veth_if", "guest_rf_if", "probe_if", "zone_tg_if"):
        value = getattr(spec, field)
        need(value is None or (isinstance(value, str) and _IF.fullmatch(value) is not None), field)
    for field in ("ssh_allow4", "tunnel_nets4", "guest_pool4", "tg_pool4", "tg_out4"):
        need(all(_net(n, 4) for n in getattr(spec, field)), field)
    need(all(_net(n, 6) for n in spec.ssh_allow6), "ssh_allow6")
    for field in ("tunnel_admin4", "link_peers4"):
        need(all(_addr4(a) for a in getattr(spec, field)), field)
    for field in ("admin_dns4", "pair_peer4", "guest_zone4", "guest_rf_zone4", "relay_host4", "probe_resp4",
                  "rfp_offer4", "rfp_self4"):
        value = getattr(spec, field)
        need(value is None or _addr4(value), field)
    for field in ("lan_space4", "guest_zone_net4", "probe_net4", "zone_tg_net4"):
        value = getattr(spec, field)
        need(value is None or _net(value, 4), field)
    need(_net(spec.probe_block4, 4), "probe_block4")
    need(_port(spec.ssh_port), "ssh_port")
    for field in ("udp_ports", "open_tcp", "open_udp", "link_channel_extra", "guest_udp_ports", "relay_udp_ports"):
        need(all(_port(p) for p in getattr(spec, field)), field)
    for field in ("link_channel_port", "pair_port", "guest_udp_port", "guest_webhook_port", "relay_port",
                  "relay_udp_port", "probe_port"):
        need(_port(getattr(spec, field), zero=True), field)
    need(spec.guest_phase in ("", "idle", "taking", "serving", "relay"), "guest_phase")
    for q in spec.quarantine_pairs:
        need(isinstance(q.link, str) and _IF.fullmatch(q.link) is not None and _addr4(q.vps) and _addr4(q.gw),
             "quarantine_pairs")
    for note in spec.ssh_notes:
        need(isinstance(note.name, str) and _HOSTNAME.fullmatch(note.name) is not None
             and all(_net(n) for n in note.nets), "ssh_notes")


# ── части текста ─────────────────────────────────────────────────────────────

def ifs(names: Sequence[str]) -> str:
    """Список имён интерфейсов литералом набора: { "awg0", "awglink" }."""
    return "{ " + ", ".join(f'"{n}"' for n in names) + " }"


def noverlap(elems: Sequence[str]) -> list[str]:
    """Элементы набора `flags interval` без пересечений: nft отвергает всю
    таблицу на «conflicting intervals» (подсеть и адрес в ней, имя DynDNS в
    подсеть списка, анонс Telegram шире выученной сети) — таблица застывала
    прежней, а сверка падала каждый такт. Пересечения схлопываются; без них —
    как есть, порядок не трогаем (текст таблицы = её состояние)."""
    items = list(elems)
    nets: list[Any]
    try:
        nets = [ipaddress.ip_network(str(e), strict=False) for e in items]
    except ValueError:
        return items                                   # не адреса — не наш случай
    overlap = False
    for fam in (4, 6):
        end = None
        for n in sorted((n for n in nets if n.version == fam), key=lambda n: (n.network_address, -n.prefixlen)):
            if end is not None and n.network_address <= end:
                overlap = True
                break
            end = n.broadcast_address
        if overlap:
            break
    if not overlap:
        return items
    out: list[str] = []
    for fam in (4, 6):
        out += [str(n) for n in ipaddress.collapse_addresses(n for n in nets if n.version == fam)]
    return out


def set_block(name: str, typ: str, elems: Sequence[str], interval: bool) -> str:
    lines = [f"    set {name} {{", f"        type {typ}"]
    items = list(elems)
    if interval:
        lines.append("        flags interval")
        items = noverlap(items)                    # пересечение — «conflicting intervals», таблица целиком мимо
    if items:
        lines.append("        elements = { " + ", ".join(items) + " }")
    lines.append("    }")
    return "\n".join(lines)


def ports(ps: Sequence[int]) -> str:
    return "{ " + ", ".join(str(p) for p in ps) + " }" if len(ps) > 1 else str(ps[0])


def note_lines(spec: HostSpec) -> list[str]:
    """Строки-комментарии файла таблицы: адреса имён вайтлиста."""
    return [f"{NOTE_MARK}{n.name} = {', '.join(n.nets)}" for n in sorted(spec.ssh_notes, key=lambda n: n.name) if n.nets]


def relay_to(spec: HostSpec) -> str:
    return f"{spec.relay_host4}:{int(spec.relay_port)}" if spec.relay_host4 and spec.relay_port else ""
