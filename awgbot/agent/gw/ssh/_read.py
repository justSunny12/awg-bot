"""_read.py — SSH-доступ шлюза: чтения — адреса из файла, порт как факт, резолв имён, экран."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from awgbot.agent.gw.model import BAD_PORT, SSHD
from awgbot.agent.gw.ssh._ports import Fact, Owner, Rec
from awgbot.agent.gw.ssh.keys import _SSH_STATIC_TTL
from awgbot.agent.gw._kit import log
from awgbot.proto.errors import ApiError

if TYPE_CHECKING:
    from awgbot.agent.gw.ssh.ops import Ssh


def no32(cidr: str) -> str:
    """Одиночный адрес — без маски: resolve_allow отдаёт /32, как CIDR."""
    return cidr[:-3] if cidr.endswith("/32") else cidr


def allow_split(env: dict[str, str]) -> list[str]:
    return [t for t in env.get("SSH_ALLOW", "").split() if t]


def merge_nets(s: "Ssh", entries: list[str]) -> list[str]:
    """Схлопнуть пересекающиеся адреса/подсети списка, имена оставить как
    есть; порядок — как ввели, поглощённые записи уходят."""
    g = s.p.guard
    literal = [e for e in entries if e[0].isdigit()]
    kept = set(g.collapse(literal))
    out: list[str] = []
    for e in entries:
        if not e[0].isdigit():
            out.append(e)
        elif e in kept and e not in out:
            out.append(e)
    # схлопывание могло породить новую подсеть (две смежные /25 → /24)
    for k in g.collapse(literal):
        if k not in out:
            out.append(k)
    return out


def static(s: "Ssh") -> tuple[Owner, int, bool]:
    sshd, mem = s.p.sshd, s.p.mem
    c = mem.get("_ssh_static_cache")
    if c and time.monotonic() - c[0] < _SSH_STATIC_TTL:
        return c[1], c[2], c[3]
    try:
        owner = sshd.owner()
        rules = sshd.omv_firewall_rules() if owner.kind == "omv" else 0
    except sshd.Error as e:
        # не узнать — не «владельца нет»: в кэш не кладём, следующий экран спросит снова;
        # смена порта читает владельца живьём и на «не узнать» откажет
        log.warning("gateway: владелец sshd_config не прочитан: %s", e)
        return sshd.no_owner(), 0, s.p.nft.ufw_active()
    ufw = s.p.nft.ufw_active()
    mem.put("_ssh_static_cache", (time.monotonic(), owner, rules, ufw))
    return owner, rules, ufw


def invalidate_static(s: "Ssh") -> None:
    s.p.mem.pop("_ssh_static_cache", None)


def allow_current(s: "Ssh") -> list[str]:
    """Адреса SSH снаружи, как записаны в firewall.env сейчас."""
    return allow_split(s.p.guard.read_env())


def port_fact(s: "Ssh", env: dict[str, str] | None = None) -> Fact:
    """(порт, на котором слушает sshd | None — не запущен, все его порты).
    sshd на нескольких портах — держим тот, что уже в firewall.env, иначе
    меньший: порядок `ss` не контракт, прыгать между тиками нельзя."""
    sshd = s.p.sshd
    try:
        ports = sshd.listening_ports()
    except sshd.Error as e:
        log.warning("gateway: порт sshd не прочитан: %s", e)
        return None, []
    if not ports:
        return None, []
    cur = (env if env is not None else s.p.guard.read_env()).get("SSH_PORT", "")
    if cur.isdigit() and int(cur) in ports:
        return int(cur), ports
    return min(ports), ports


def resolve(s: "Ssh", allow: list[str], env: dict[str, str]) -> tuple[list[str], list[str], list[str]]:
    """(адреса для набора: IP/CIDR как есть + резолв имён + удержанные,
    нерезолвящиеся имена, удержанные прошлые адреса). DNS молчит — держим
    прошлый адрес: из кэша резолвера, а после рестарта агента — из
    SSH_ALLOW_RESOLVED файла (fail-closed, не пусто)."""
    v4, _v6, bad = s.p.nft.resolve_allow(allow)
    v4 = [no32(x) for x in v4]
    literal = [a for a in allow if a[0].isdigit()]
    held: list[str] = []
    if bad:
        prev = [t for t in env.get("SSH_ALLOW_RESOLVED", "").split() if t]
        held = [p for p in prev if p not in v4 and not s.p.guard.overlaps(p, literal)]
    return v4 + held, bad, held


def screen(s: "Ssh", info: Rec | None = None, fact: Fact | None = None, conf: bool = True) -> Rec:
    """Всё для раздела и панели одним снимком. info — уже снятый
    table_info, fact — уже снятый факт порта (тик отдаёт свои, чтобы
    не ходить в nft и ss дважды); conf — звать ли `sshd -T` (строка «в
    конфиге 2222, слушает 22» нужна только разделу, не панели)."""
    g, sshd = s.p.guard, s.p.sshd
    env = g.read_env()
    port, ports = fact if fact is not None else port_fact(s, env)
    env_port = int(env["SSH_PORT"]) if env.get("SSH_PORT", "").isdigit() else None
    conf_ports: list[int] = []
    if conf:
        try:
            conf_ports = sshd.effective_ports()
        except sshd.Error:
            conf_ports = []
    owner, omv_rules, ufw = static(s)
    allow = allow_split(env)
    v4, bad, held = resolve(s, allow, env)
    if info is None:
        try:
            info = g.table_info()
        except g.Error:
            info = None
    chains = (info or {}).get("chains", set())
    return {
        "port": port if port is not None else (env_port or 22),
        "sshd_down": port is None,
        "ports": ports,                       # все порты sshd; >1 — предупреждение
        "env_port": env_port,
        "conf_ports": conf_ports,             # sshd -T: «в конфиге 2222, слушает 22»
        "owner": owner.kind, "owner_where": owner.where, "owner_port": owner.port,
        "owner_detail": owner.detail, "owner_files": list(owner.files),
        "filter": env.get("SSH_FILTER") == "1",
        "allow": allow,
        "resolved": v4,
        "unresolved": bad,
        "held": held,                         # прошлые адреса нерезолвящихся имён
        "admin_ips": g.unit_admin_ips() + g.read_extra(),
        "server": g.server_host(),
        "lan": sorted((info or {}).get("sets", {}).get("lan4", set())),
        "peer_nets": sorted((info or {}).get("sets", {}).get("peer_nets4", set())),
        "new_plumbing": bool(info) and "ssh_in" in chains,
        "table_ports": dict((info or {}).get("ssh_ports", {})),
        "ufw": ufw,
        "omv_rules": omv_rules,
    }


def port_busy(s: "Ssh", port: int) -> str:
    """Кто слушает порт («?» — сокет есть, имя не видно); пусто — свободен.
    Не порт — `failed{why: bad_port}`; sshd или служба хоста не ответили —
    `failed{why: sshd, detail}`."""
    sshd = s.p.sshd
    if not sshd.valid_port(port):
        raise ApiError("failed", {"why": BAD_PORT})
    try:
        return sshd.port_busy(int(port))
    except sshd.Error as e:
        raise ApiError("failed", {"why": SSHD, "detail": str(e)}) from None
