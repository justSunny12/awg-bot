"""lan.py — локальная сеть: списки, свои домены, резолвер, сервисы соседних сетей.

Чтения хоста (свой резолвер, адреса интерфейсов, обзор mDNS, состояние служб) —
через core (`dns.*`, `iface.*`, `unit.*`); помощники локальной сети
(`awg-lan-*.sh`) пока запускаются здесь — им нужен механизм заданий core."""
from __future__ import annotations

import ipaddress
import os
import re
from typing import Callable, Optional, TypeVar

from awgbot.common import config
from awgbot.util import kvfile
from awgbot.infra import gwguard as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде
from awgbot.proto.errors import RemoteError

from .common import LAN_SCRIPT_TIMEOUT

T = TypeVar("T")


def _dns():
    from awgbot.infra import coreclient
    return coreclient.dns()


def _quiet(call: Callable[[], T], default: T) -> T:
    """Чтение на тик: отказ core или аргумент не по договору — `default`.
    Ветка гостя — у вызывающих, до обращения."""
    try:
        return call()
    except (RemoteError, ValueError):
        return default


def _unit_active(unit: str) -> Optional[bool]:
    """Жив ли юнит (`unit.state` у core); None — не узнать."""
    from awgbot.infra import coreclient
    st = _quiet(lambda: coreclient.unit().state(unit), None)
    if st is None or not st.active:
        return None
    return st.active == "active"


def lists_status() -> dict:
    """Что записал скрипт списков: updated_at, domains, nets, rc."""
    return kvfile.read(pkg.Path(pkg.LAN_STATUS_FILE))


def lan_own_lists() -> tuple[int, int]:
    """(в туннель, напрямую) — персональные списки, строки nftset=."""
    def _count(name: str) -> int:
        try:
            text = pkg.Path(f"{pkg.DNSMASQ_D}/{name}").read_text(encoding="utf-8")
        except OSError:
            return 0
        return sum(1 for ln in text.splitlines() if ln.startswith("nftset="))
    return _count(pkg.OWN_LIST_FILES[0]), _count(pkg.OWN_LIST_FILES[1])


def dnsmasq_active() -> Optional[bool]:
    if config.GUEST:
        return None
    return _unit_active("dnsmasq.service")


def upstream_stats() -> Optional[dict[str, tuple[int, int]]]:
    """Статистика апстримов dnsmasq без единого запроса наружу: `servers.bind`
    в классе CHAOS отдаёт по каждому серверу «отправлено / отказов». None —
    dig нет или dnsmasq не ответил.

    Раньше апстрим проверялся живым запросом к github.com каждым тиком: при TTL
    в минуту dnsmasq почти каждый раз уходил наружу — один и тот же запрос раз
    в три минуты, тот самый периодический рисунок, от которого уходим."""
    if config.GUEST:
        return None
    lines = _quiet(lambda: _dns().query_local("servers.bind", "TXT", "CH"), None)
    if lines is None:
        return None
    out: dict[str, tuple[int, int]] = {}
    for m in re.finditer(r'"([0-9a-fA-F.:#@\w-]+)\s+(\d+)\s+(\d+)"', "\n".join(lines)):
        out[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return out


def iface_for_subnet(net: str) -> Optional[tuple[str, str]]:
    """(интерфейс, адрес) с адресом из подсети — тем же правилом, что
    lan_iface_for в скрипте обвязки; None — нет или не прочиталось."""
    if config.GUEST:
        return None
    from awgbot.infra import coreclient
    try:
        want = ipaddress.ip_network(net, strict=False)
    except ValueError:
        return None
    links = _quiet(lambda: coreclient.iface().addrs_all(), None)
    if links is None:
        return None
    for link in links:
        name = str(link.name)
        if name == "lo" or name.startswith(("awg", "veth", "br-", "docker")):
            continue
        for cidr in link.addrs:
            addr = str(cidr).split("/", 1)[0]
            if ipaddress.ip_address(addr) in want:
                return name, addr
    return None


def run_lan_lists(timeout: int = 600, from_dir: str = "") -> tuple[bool, str]:
    """Обновить списки скриптом обвязки. (ok, хвост вывода). from_dir — фиды
    не качать, а взять готовыми оттуда (их привёз канал линка)."""
    import os
    env = dict(os.environ)
    if from_dir:
        env["AWG_LAN_FROM"] = from_dir
    try:
        proc = pkg.subprocess.run([pkg.LAN_LISTS_SCRIPT], capture_output=True, timeout=timeout, env=env)
    except FileNotFoundError:
        return False, "скрипта списков нет — «🚑 Восстановить»; не поможет — обнови агента шлюза: скрипты приезжают с ним"
    except pkg.subprocess.TimeoutExpired:
        return False, "таймаут обновления списков"
    except OSError as e:
        return False, str(e)
    tail = (proc.stdout + proc.stderr).decode(errors="replace").strip().splitlines()[-3:]
    return proc.returncode == 0, "\n".join(tail)


def avahi_browse_available() -> bool:
    """Есть ли на хосте программа обзора mDNS (пакет avahi-utils) — со слов core."""
    if config.GUEST:
        return False
    return bool(_quiet(lambda: _dns().mdns_ready(), False))


def avahi_active() -> Optional[bool]:
    """Запущен ли avahi-daemon: без него SMB-серверы этой сети соседям не
    видны. None — не узнать."""
    if config.GUEST:
        return None
    return _unit_active("avahi-daemon.service")


def avahi_browse() -> Optional[str]:
    """Обзор mDNS `_smb._tcp` у core — что объявляют в локальной сети. Запрос
    не покидает её сегмент. None — утилиты нет или обзор не удался (промахом
    гистерезиса не считается)."""
    if config.GUEST:
        return None
    return _quiet(lambda: _dns().mdns_browse("_smb._tcp"), None)


def run_lan_services(path: str = "", timeout: int = LAN_SCRIPT_TIMEOUT) -> tuple[bool, str]:
    """Установить файл записей соседей в dnsmasq помощником обвязки (проверка
    построчно, --test, рестарт с откатом); без пути — снять файл. (ok, хвост)."""
    try:
        proc = pkg.subprocess.run([pkg.LAN_SERVICES_SCRIPT, *([path] if path else [])],
                              capture_output=True, timeout=timeout)
    except FileNotFoundError:
        return False, "отсутствует скрипт — «🚑 Восстановить»; не поможет — обнови агента шлюза: скрипты приезжают с ним"
    except pkg.subprocess.TimeoutExpired:
        return False, f"скрипт не ответил за {timeout} с"
    except OSError as e:
        return False, str(e)
    tail = (proc.stdout + proc.stderr).decode(errors="replace").strip().splitlines()[-3:]
    return proc.returncode == 0, "\n".join(tail)


def dns_local(name: str, qtype: str = "PTR") -> Optional[list[str]]:
    """Что отдаёт свой dnsmasq по имени (`dns.query_local` у core). None — dig
    нет или не ответил; пустой список — записи нет."""
    if config.GUEST:
        return None
    lines = _quiet(lambda: _dns().query_local(name, qtype, "IN"), None)
    return None if lines is None else list(lines)


def lan_domain_has_sync() -> bool:
    """Скрипт своих списков умеет `sync` (метка в шапке): без неё обвязка
    старого образца — канон применять нечем, нужен реассерт."""
    try:
        with open(pkg.LAN_DOMAIN_SCRIPT, encoding="utf-8", errors="replace") as f:
            return "# awg-lan-domain: sync" in f.read(8192)
    except OSError:
        return False


def run_lan_domain(cmd: str, domains: list[str], timeout: int = LAN_SCRIPT_TIMEOUT) -> tuple[bool, str]:
    """Свои списки: add | ru | del | list | sync. (ok, вывод)."""
    try:
        # AWG_HTML=1 — домены в итоге моноширинным (<code>): вывод уходит в чат;
        # в терминале (awg-bot lan …) скрипт печатает голый текст
        proc = pkg.subprocess.run([pkg.LAN_DOMAIN_SCRIPT, cmd, *domains], capture_output=True, timeout=timeout,
                              env={**os.environ, "AWG_HTML": "1"})
    except FileNotFoundError:
        return False, "отсутствует скрипт — «🚑 Восстановить»; не поможет — обнови агента шлюза: скрипты приезжают с ним"
    except pkg.subprocess.TimeoutExpired:
        return False, f"скрипт не ответил за {timeout} с"
    except (OSError, pkg.subprocess.SubprocessError) as e:
        return False, str(e)
    return proc.returncode == 0, (proc.stdout + proc.stderr).decode(errors="replace").strip()
