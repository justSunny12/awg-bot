"""lan.py — локальная сеть: списки, свои домены, резолвер, сервисы соседних сетей.

Чтения хоста (свой резолвер, адреса интерфейсов, обзор mDNS, состояние служб) —
через core (`dns.*`, `iface.*`, `unit.*`); помощники локальной сети
(`awg-lan-*.sh`) запускает тоже core (`lan.*`) заданиями — здесь просьба, опрос
итога и слова для человека. Входные файлы помощников (полный список, домены
для набора, записи соседей) пишет core из текста вызова; агент кладёт только
каталог фидов. Процессов у агента нет."""
from __future__ import annotations

import errno
import ipaddress
import os
import re
import time
from typing import Any, Callable, Optional, Sequence, TypeVar

from awgbot.common import config
from awgbot.util import kvfile
from awgbot.infra import gwguard as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде
from awgbot.proto.errors import RemoteError

from .common import LAN_LISTS_TIMEOUT, LAN_SCRIPT_TIMEOUT, OWN_FILL_TIMEOUT, core_refused
from .script import GUEST_REFUSED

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


JOB_POLL_S = 50                  # один опрос задания core (предел `job.wait`)
JOB_SLACK_S = 60                 # запас к сроку программы у core: запись входного файла, снятие по сроку, шаг опроса
# Идёт задание того же вида — ждём его, как прежде помощник ждал соседа на своём замке (списки — до
# двух минут, свои списки и записи — до минуты), и только потом отвечаем «занято»: фиды, пришедшие
# каналом посреди ручного обновления, и полный список посреди правки из чата применялись сами
BUSY_WAIT_LISTS_S = 120
BUSY_WAIT_S = 60
BUSY_STEP_S = 0.5                # шаг повтора: прежде помощник шёл сразу за соседом — задержка должна быть незаметной
NO_LISTS_SCRIPT = "скрипта списков нет — «🚑 Восстановить»; не поможет — обнови агента шлюза: скрипты приезжают с ним"
NO_SCRIPT = "отсутствует скрипт — «🚑 Восстановить»; не поможет — обнови агента шлюза: скрипты приезжают с ним"


def _lan():
    from awgbot.infra import coreclient
    return coreclient.lan()


def _start(start: Callable[[], Any], busy_wait: float) -> Any:
    """Начать задание; идёт такое же (`busy{why: job}`) — пробовать снова, пока не выйдет `busy_wait`."""
    deadline = time.monotonic() + busy_wait
    while True:
        try:
            return start()
        except RemoteError as e:
            if (e.name, e.data.get("why")) != ("busy", "job") or time.monotonic() + BUSY_STEP_S > deadline:
                raise
        time.sleep(BUSY_STEP_S)


def _job(what: str, start: Callable[[], Any], *, limit: int, missing: str, busy: str, late: str,
         full: bool = False, busy_wait: float | None = None) -> tuple[bool, str]:
    """Задание помощника у core: начать (`start`) и дождаться итога опросом
    `job.wait` (факта `job.done` у агента пока нет) — не дольше срока программы
    `limit` с запасом. (ok, вывод). `missing` — помощника нет на диске, `busy` —
    задание того же вида шло дольше `busy_wait`, `late` — срок вышел (у core или у опроса; задание
    core опросом не снимается). `full` — вывод нужен целиком: у итога задания
    только хвост, длинный дочитывается `lan.output`. Входной файл помощника у
    core не записался — `OSError` с тем же errno: причину человеку называет
    вызывающий."""
    from awgbot.core.job.model import OUT_MAX
    from awgbot.infra import coreclient
    try:
        started = _start(start, BUSY_WAIT_S if busy_wait is None else busy_wait)
        deadline = time.monotonic() + limit + JOB_SLACK_S
        while True:
            job = coreclient.job().wait(started.job, JOB_POLL_S)
            if job.done:
                break
            if time.monotonic() >= deadline:
                return False, late
        out = str(job.out)
        if full and len(out) >= OUT_MAX:                 # хвост мог быть обрезан — вывод целиком
            out = str(_quiet(lambda: _lan().output(job.id).out, out))
    except RemoteError as e:
        why = str(e.data.get("why") or "")
        if (e.name, why) == ("unavailable", "script"):
            return False, missing
        if (e.name, why) == ("busy", "job"):
            return False, busy
        return False, str(core_refused(what, e))
    except ValueError as e:                              # аргумент не по договору — до соединения
        return False, f"{what}: {e}"
    how = str(job.how)
    if job.ok or how.startswith("rc "):                  # помощник отработал: итог — его код и вывод
        return bool(job.ok), out
    if how == "timeout":
        return False, late
    if how == "script":
        return False, missing
    if how.startswith("write "):
        raise OSError(getattr(errno, how[6:], errno.EIO), "входной файл помощника не записан")
    return False, f"{what}: служба хоста отказала ({', '.join(w for w in (how, out) if w)})"


def _tail(got: tuple[bool, str]) -> tuple[bool, str]:
    return got[0], "\n".join(got[1].strip().splitlines()[-3:])


def run_lan_lists(timeout: int = LAN_LISTS_TIMEOUT, from_dir: str = "") -> tuple[bool, str]:
    """Обновить списки помощником обвязки (у core, заданием). (ok, хвост вывода).
    `from_dir` — фиды не качать, а взять готовыми из каталога фидов (их привёз
    канал линка; путь знает и core). `timeout` — прежний параметр: срок держит core."""
    if config.GUEST:
        return False, GUEST_REFUSED
    return _tail(_job("списки", lambda: _lan().lists_refresh(bool(from_dir)), limit=LAN_LISTS_TIMEOUT,
                      missing=NO_LISTS_SCRIPT, busy="обновление списков уже идёт", late="таймаут обновления списков",
                      busy_wait=BUSY_WAIT_LISTS_S))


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


def run_lan_services(text: str = "", timeout: int = LAN_SCRIPT_TIMEOUT) -> tuple[bool, str]:
    """Установить записи соседей в dnsmasq помощником обвязки (проверка
    построчно, --test, рестарт с откатом) у core, заданием: `text` — файл
    записей, core кладёт его сам; пусто — снять файл. (ok, хвост). Файл у core
    не записался — `OSError`. `timeout` — прежний параметр: срок держит core."""
    if config.GUEST:
        return False, GUEST_REFUSED
    return _tail(_job("записи сервисов", lambda: _lan().services_put(text), limit=LAN_SCRIPT_TIMEOUT, missing=NO_SCRIPT,
                      busy="записи сервисов сейчас применяются — повтори позже",
                      late=f"скрипт не ответил за {LAN_SCRIPT_TIMEOUT} с"))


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


_ARG_RE = re.compile(r"[a-z0-9][a-z0-9.-]{0,252}")      # что core примет аргументом: знаки домена, не с дефиса


def _domain_args(raw: Sequence[str]) -> tuple[list[str], list[str]]:
    """Присланное человеком → (аргументы помощнику, строки о пропущенных). Разбор —
    тот же, что у помощника (схема, путь и `www.` прочь, регистр нижний): core
    берёт аргументом только знаки домена, а помощник и прежде называл остальное
    этой же строкой. Правило домена (зона, метки) применяет помощник."""
    args: list[str] = []
    skipped: list[str] = []
    for item in raw:
        d = re.sub(r"^www\.", "", re.sub(r"/.*$", "", re.sub(r"^[a-zA-Z]+://", "", str(item)), flags=re.S))
        d = re.sub(r"[A-Z]", lambda m: m.group().lower(), d)
        if _ARG_RE.fullmatch(d):
            args.append(d)
        else:
            skipped.append(f"{d}: не похоже на домен, пропущен")
    return args, skipped


def run_lan_domain(cmd: str, domains: Sequence[str], timeout: int = LAN_SCRIPT_TIMEOUT, text: str = "") -> tuple[bool, str]:
    """Свои списки помощником обвязки у core: add | ru | del (домены из чата) |
    list | sync (`text` — полный список строками «vpn d» / «ru d») | fill
    (`domains` — домены «в туннель», адреса в набор; долго). (ok, вывод целиком).
    Входные файлы sync и fill кладёт core; не записались — `OSError`.
    `timeout` — прежний параметр: сроки держит core."""
    if config.GUEST:
        return False, GUEST_REFUSED
    busy = "свои списки сейчас правятся — повтори позже"
    late = f"скрипт не ответил за {LAN_SCRIPT_TIMEOUT} с"
    if cmd == "list":
        try:
            got = _lan().domain_list()
        except RemoteError as e:
            if (e.name, e.data.get("why")) == ("unavailable", "script"):
                return False, NO_SCRIPT
            return False, str(core_refused("свои списки", e))
        return bool(got.ok), str(got.out)
    if cmd == "sync":
        return _job("свои списки", lambda: _lan().domain_sync(text), limit=LAN_SCRIPT_TIMEOUT,
                    missing=NO_SCRIPT, busy=busy, late=late, full=True)
    if cmd == "fill":
        names = tuple(str(d) for d in domains)
        return _job("свои списки", lambda: _lan().domain_fill(names), limit=OWN_FILL_TIMEOUT, missing=NO_SCRIPT,
                    busy="набор уже пополняется — повтори позже", late=f"скрипт не ответил за {OWN_FILL_TIMEOUT} с", full=True,
                    busy_wait=0)
    if cmd not in ("add", "ru", "del"):
        return False, f"свои списки: команды {cmd!r} нет"
    if not os.path.exists(pkg.LAN_DOMAIN_SCRIPT):
        return False, NO_SCRIPT
    args, skipped = _domain_args(domains)
    if not args:                                         # помощник и прежде на таком отвечал кодом 0 и этими строками
        return True, "\n".join(skipped)
    # html — домены в итоге моноширинным (<code>): вывод уходит в чат
    ok, out = _job("свои списки", lambda: _lan().domain_edit(cmd, tuple(args), True),
                   limit=LAN_SCRIPT_TIMEOUT, missing=NO_SCRIPT, busy=busy, late=late, full=True)
    return ok, "\n".join([*skipped, out]) if skipped and ok else out
