"""
gwservices.py — сервисы соседних сетей.

SMB-серверы локальной сети одного шлюза видны в Finder на Mac в сети другого
шлюза без multicast через туннели: агент-источник находит их по mDNS
(`avahi-browse`), список едет каналом линка на сервер AWG, тот раздаёт его
шлюзам-соседям по функции «доступ между подсетями», а агент-получатель кладёт
записи DNS-SD (RFC 6763) в dnsmasq под доменом обзора. Модуль общий для обеих
ролей: формат записи и чистка обязаны совпадать на концах, а сборка файла
dnsmasq — единственная точка, где данные с чужой машины превращаются в
конфиг. Ни одного сетевого вызова и чтения с хоста здесь нет — чистые функции.

Запись: {"t": тип, "n": имя инстанса (что покажет Finder), "h": метка хоста в
домене обзора, "p": порт, "a": IPv4}. Только ASCII в именах: dnsmasq в Debian
собран с IDN2 и переводит не-ASCII в punycode, а Finder показал бы «xn--…».
Регистр dnsmasq приводит к нижнему — известное ограничение, в чистке его не
сохраняем нарочно.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re

from awgbot.common import smbdns
from awgbot.util import nets as nets_util
from awgbot.infra import updates as _updates
from awgbot.infra import gwguard

SERVICE_TYPES = smbdns.SERVICE_TYPES    # пока только SMB: шаблоны файла и помощника завязаны на него
BROWSE_DOMAIN = smbdns.BROWSE_DOMAIN    # зарезервирован ICANN, апстримом не уходит
MAX_OWN = 32                            # записей у одного слота
MAX_PEER = smbdns.MAX_PEER              # записей у получателя в сумме
CONF_NAME = gwguard.PEER_SERVICES_CONF_NAME       # файл в /etc/dnsmasq.d на получателе

_NAME_RE = smbdns.NAME_RE
_HOST_RE = smbdns.HOST_RE
_NAME_STRIP_RE = re.compile(r"[^A-Za-z0-9 _-]+")
_HOST_STRIP_RE = re.compile(r"[^A-Za-z0-9-]+")
_D = BROWSE_DOMAIN.replace(".", r"\.")
# Построчный белый список файла dnsmasq — те же шаблоны, что в помощнике
# awg-lan-services.sh (routing-gw-setup.sh): последний рубеж на шлюзе против
# server=/address=/conf-file= из канала. Агент проверяет им файл до записи
# (lines_ok), помощник — своим grep; тест сверяет оба набора.
LINE_RES = tuple(re.compile(p) for p in (
    r"^#.*$",
    r"^local=/" + _D + r"/$",
    r"^ptr-record=l?b\._dns-sd\._udp\.([0-9]{1,3}\.){4}in-addr\.arpa," + _D + r"$",
    r"^ptr-record=l?b\._dns-sd\._udp\." + _D + r"," + _D + r"$",
    r"^ptr-record=_services\._dns-sd\._udp\." + _D + r",_smb\._tcp\." + _D + r"$",
    r'^ptr-record=_smb\._tcp\.' + _D + r',"[A-Za-z0-9 _-]{1,63}\._smb\._tcp\.' + _D + r'"$',
    r'^srv-host="[A-Za-z0-9 _-]{1,63}\._smb\._tcp\.' + _D + r'",[A-Za-z0-9-]{1,63}\.' + _D + r',[0-9]{1,5}$',
    r'^txt-record="[A-Za-z0-9 _-]{1,63}\._smb\._tcp\.' + _D + r'",""$',
    r"^host-record=[A-Za-z0-9-]{1,63}\." + _D + r",[0-9]{1,3}(\.[0-9]{1,3}){3}$",
))


version_at_least = _updates.version_at_least     # сравнение версий живёт у обновлений


def ip_in_nets(addr: str, nets) -> bool:
    try:
        ip = ipaddress.IPv4Address(str(addr).strip())
    except ValueError:
        return False
    return any(ip in n for n in nets_util.parse(nets))


def _unescape(s: str) -> str:
    """avahi-browse -p экранирует «;» и пробелы десятичными \\DDD."""
    return re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1))), s)


def clean_name(raw: str) -> str:
    """Имя инстанса: только ASCII-набор, пробелы схлопнуты, без краевых, до 63."""
    s = _NAME_STRIP_RE.sub("", _unescape(str(raw)))
    return " ".join(s.split())[:63].strip()


def clean_host(raw: str) -> str:
    """Метка хоста в домене обзора: из «NASPi5.local» → «naspi5»; невалидная — пусто."""
    s = str(raw).strip().lower()
    if s.endswith("."):
        s = s[:-1]
    if s.endswith(".local"):
        s = s[:-6]
    s = _HOST_STRIP_RE.sub("", s.split(".")[0])[:63].strip("-")
    return s if s and _HOST_RE.fullmatch(s) else ""


def parse_avahi(text: str, own_nets) -> list[dict]:
    """Разобрать вывод `avahi-browse -rtpk _smb._tcp`: только разрешённые
    строки («=»), только IPv4 из своих подсетей, дубли по (адрес, порт) — одна
    запись, не больше MAX_OWN. Строки «+» (без адреса) и IPv6 — мимо."""
    out: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for line in (text or "").splitlines():
        if not line.startswith("="):
            continue
        f = line.split(";")
        if len(f) < 9 or f[2] != "IPv4":
            continue
        stype, addr = f[4].strip(), f[7].strip()
        if stype not in SERVICE_TYPES or not ip_in_nets(addr, own_nets):
            continue
        try:
            port = int(f[8])
        except ValueError:
            continue
        if not 1 <= port <= 65535 or (addr, port) in seen:
            continue
        host = clean_host(_unescape(f[6])) or "h-" + addr.replace(".", "-")
        name = clean_name(f[3]) or host
        seen.add((addr, port))
        out.append({"t": stype, "n": name, "h": host, "p": port, "a": addr})
        if len(out) >= MAX_OWN:
            break
    return sorted(out, key=lambda r: (r["a"], r["p"]))


def clean(items, allowed_nets, limit: int = MAX_PEER) -> list[dict]:
    """Недоверенные записи → только те, что целиком совпали с набором: закрытые
    поля, fullmatch по шаблонам, адрес из allowed_nets, тип из списка. Не
    прошла — выбрасывается, не «чинится»; остальные живут."""
    out: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for raw in list(items or [])[: limit * 4]:
        if not isinstance(raw, dict):
            continue
        t, n, h, p, a = (raw.get(k) for k in ("t", "n", "h", "p", "a"))
        if t not in SERVICE_TYPES or not isinstance(n, str) or not isinstance(h, str):
            continue
        if not _NAME_RE.fullmatch(n) or n != n.strip() or "  " in n:
            continue
        if not _HOST_RE.fullmatch(h) or h != h.lower():
            continue
        try:
            port = int(p)
        except (TypeError, ValueError):
            continue
        if not 1 <= port <= 65535 or not isinstance(a, str) or not ip_in_nets(a, allowed_nets):
            continue
        if (a, port) in seen:
            continue
        seen.add((a, port))
        out.append({"t": t, "n": n, "h": h, "p": port, "a": a})
        if len(out) >= limit:
            break
    return sorted(out, key=lambda r: (r["a"], r["p"]))


def feed_hash(items) -> str:
    """Отпечаток списка: sha256 канонического JSON; пустой список — пустая
    строка (пустое к пустому не едет вовсе)."""
    if not items:
        return ""
    canon = json.dumps(sorted(items, key=lambda r: (r["a"], r["p"])), sort_keys=True,
                       separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


reverse_zone = smbdns.reverse_zone      # обратная зона подсети получателя (RFC 6763 §11)


def render_dnsmasq(items, own_nets, digest: str = "", owner: str = "") -> str:
    """Файл записей для dnsmasq получателя. Пустой список —
    пустая строка: файл снимается, а не пишется пустым. owner — первая строка
    (комментарий): у шлюза-получателя и у резолвера админа на сервере своя.
    Текст собирает общий рендер (`common/smbdns`) — тот же, что у core для
    резолвера администратора."""
    items = clean(items, ["0.0.0.0/0"], MAX_PEER) if items else []
    if not items:
        return ""
    zones = smbdns.zones_of(str(n) for n in nets_util.parse(own_nets))
    return smbdns.render(items, zones, owner or "# awg-bot (шлюз): сервисы соседних сетей. Владелец — awg-lan-services.sh.",
                         digest or feed_hash(items))


def lines_ok(text: str) -> bool:
    """Каждая непустая строка файла совпадает с одним из LINE_RES."""
    for line in (text or "").splitlines():
        if line and not any(p.fullmatch(line) for p in LINE_RES):
            return False
    return True

