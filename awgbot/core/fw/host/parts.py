"""parts.py — из чего собирается текст таблицы файервола хоста: имена, наборы,
проверка формы спецификации и мелкие части текста.

Форма значений проверяется у текста (`check`): спецификацию собирают не здесь,
и строка не по форме стала бы в тексте правилом.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final, Sequence

from awgbot.common.nets import noverlap
from awgbot.core.fw._res import FAMILY as FAMILY
from awgbot.core.fw._res import GUARD
from awgbot.core.fw.model import HostSpec

NAME: Final = GUARD
TABLE: Final = f"{FAMILY} {NAME}"

SET_ALLOW4: Final = "ssh_allow4"
SET_ALLOW6: Final = "ssh_allow6"
SET_TUNNEL_NETS: Final = "tunnel_nets4"
SET_TUNNEL_ADMIN: Final = "tunnel_admin4"
SET_LINK_PEERS: Final = "link_peers4"          # адреса шлюзов в линках: им и только им открыт порт канала
SET_TG_POOL: Final = "tg_pool4"                # пул адресов Telegram: только с них порт вебхука уходит в зону
SET_TG_SEEN: Final = "tg_seen4"                # SYN на порт вебхука вне пула: адрес → число (обучение пула)
SET_TG_OUT: Final = "tg_out4"                  # набор Telegram для выхода агентов шлюзов из зоны
SET_TUNNEL_SSH: Final = "tunnel_ssh4"          # туннельные адреса списка входа: к sshd из туннеля
# наборы, которые читаются по имени (`HostSet`)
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

class SpecError(ValueError):
    """Спецификация не по форме: поле и что с ним не так (`shape` — значение не той формы,
    `range` — туннельный адрес списка входа вне подсетей туннеля)."""

    def __init__(self, field: str, why: str = "shape") -> None:
        super().__init__(f"спецификация файервола не по форме: {field}")
        self.field = field
        self.why = why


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
            raise SpecError(field)

    for field in ("tunnel_ifs", "nat_exclude_ifs", "peer_link_ifs", "peer_link_block", "link_ifs", "wan_ifs",
                  "quarantine_ifs"):
        need(all(isinstance(i, str) and _IF.fullmatch(i) for i in getattr(spec, field)), field)
    for field in ("pair_if", "guest_veth_if", "guest_rf_if", "probe_if", "zone_tg_if"):
        value = getattr(spec, field)
        need(value is None or (isinstance(value, str) and _IF.fullmatch(value) is not None), field)
    for field in ("ssh_allow4", "tunnel_nets4", "tunnel_ssh4", "guest_pool4", "tg_pool4", "tg_out4"):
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
    for field in ("udp_ports", "open_tcp", "open_udp", "link_channel_extra", "guest_udp_ports", "relay_udp_ports",
                  "tunnel_ssh_ports"):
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
    # туннельный адрес списка входа открывает sshd из туннеля — только целиком внутри подсетей туннеля:
    # сеть, лишь содержащая их (`0.0.0.0/0`), открыла бы туннель всем
    tunnel = [ipaddress.IPv4Network(n, strict=False) for n in spec.tunnel_nets4]
    for entry in spec.tunnel_ssh4:
        net = ipaddress.IPv4Network(entry, strict=False)
        if not any(net.subnet_of(t) for t in tunnel):
            raise SpecError("tunnel_ssh4", "range")


def tunnel_ports(spec: HostSpec) -> list[int]:
    """Порты правила входа из туннеля: названные (порт таблицы и порты sshd) без повторов,
    по возрастанию; не названы — порт таблицы."""
    return sorted({int(p) for p in spec.tunnel_ssh_ports}) or [int(spec.ssh_port)]


# ── части текста ─────────────────────────────────────────────────────────────

def ifs(names: Sequence[str]) -> str:
    """Список имён интерфейсов литералом набора: { "awg0", "awglink" }."""
    return "{ " + ", ".join(f'"{n}"' for n in names) + " }"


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
