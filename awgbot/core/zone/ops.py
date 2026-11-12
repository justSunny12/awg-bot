"""ops.py — исполнение команд модуля zone.

Скрипт зоны берётся из каталога поставки core; окружение собирается здесь:
пути зоны — константы (с теми же переопределениями `RSV_*` из окружения
процесса, что у прежней обёртки — стенд поднимает несколько зон на одном
хосте), подсети и таблица — `ZoneNets` вызова, параметры клона — по форме.
Секретное (ключи клона) идёт скрипту вводом и в файлы хранилища гостя (0600),
в аргументы и журнал не попадает. Строки «ВНИМАНИЕ» скрипта при коде 0 — в
журнал предупреждением.

Гостевой экземпляр работает от своего пользователя (`GUEST_USER`), и его
хранилище и диск — его каталоги: core пишет туда только закладкой
(`Host.place` — ссылка на пути не проходит), сразу с владельцем-гостем, и
оттуда ничего не читает.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import pwd
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Callable, Final, Mapping

from awgbot.common import timeouts
from awgbot.common.rsvsize import DB_SIZE_CEIL, store_mb
from awgbot.core.job.model import Started
from awgbot.core.os.host import Host, errno_word, tail
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.zone import memcap, net
from awgbot.core.zone.model import (GUEST, GUEST_USER, USER, Clone, GuestFile, KvLine, OpenState, PeerState, Probe, QuoEnv,
                                    Script, Tool, WebhookCert, ZoneNets)
from awgbot.core.zone.opener import OPEN_DIR, Opener
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.transport.fds import close_all
from awgbot.proto.types import Addr4, Fd, IfAddr4, IfName, Port

log = logging.getLogger("awgbot.core")

SCRIPT: Final = "reserve-zone-setup.sh"
QUO_SCRIPT: Final = "quorum-probe-setup.sh"
GUEST_UNIT: Final = "awg-bot-guest.service"
TOOLS: Final = ("dnsmasq", "conntrack")
# пути зоны — те же имена и умолчания, что у скрипта и прежней обёртки; переопределение окружением процесса
ZONE: Final = os.environ.get("RSV_ZONE", "awg-guest")
RUN_DIR: Final = os.environ.get("RSV_RUN", "/run/awg-bot-guest")
VAR_DIR: Final = os.environ.get("RSV_VAR", "/var/lib/awg-bot-guest")
STATE_DIR: Final = os.environ.get("RSV_STATE_DIR", "/run/awg-bot/rsv")
LINKS_DIR_DEFAULT: Final = "/var/lib/awg-bot/reserve/links"
# зонды кворума: пространство и каталоги конфигов по ролям — те же имена и переопределения, что у прежней обёртки
QUO_NS: Final = os.environ.get("QUO_NS", "awg-quo")
QUO_DIRS: Final = {"server": os.environ.get("QUO_CONF_DIR") or f"{os.environ.get('AWG_BOT_DATA_DIR', '/var/lib/awg-bot')}/quorum",
                   "gateway": os.environ.get("QUO_CONF_DIR") or "/var/lib/awg-gw/quorum"}
READ_S: Final = 30.0                                  # --plan / --status: класс «применение»
SHOW_S: Final = timeouts.LOCAL_READ - 1.0             # живость юнита гостя: класс «чтение»
SCRIPT_S: Final = timeouts.LOCAL_SCRIPT - 10.0        # режимы класса «скрипт»: ответ успевает уйти
STORE_S: Final = timeouts.LOCAL_APPLY - 10.0
TAKE_S: Final = 240.0                                 # заданием: клон, veth, резолвер, юниты гостя
# снятие и стирание зоны после ожидания подъёма: скрипту — не меньше. Снятие — остановка гостя (у его юнита
# TimeoutStopSec=30), резолвера и наблюдения, затем интерфейсы, правила и файлы — секунды; 50 с — с запасом
DROP_MIN_S: Final = 50.0
# ожидание идущего подъёма и скрипт снятия вместе — не дольше срока скрипта: ответ успевает уйти
TAKE_WAIT_S: Final = SCRIPT_S - DROP_MIN_S
MEMINFO: Final = memcap.MEMINFO                       # память хоста — для верха потолков памяти зоны
APT_UPDATE_S: Final = 300.0
APT_S: Final = 900.0
UNIT_S: Final = 60.0
_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")
_RELAY: Final = re.compile(r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}:[1-9][0-9]{0,4}")
_ENDPOINT: Final = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9.-]{0,62}|\[[0-9A-Fa-f:.]{2,45}\]):[1-9][0-9]{0,4}")
_OBF: Final = re.compile(r"[0-9]{1,10}(?:-[0-9]{1,10})?")
_OBF_KEYS: Final = frozenset({"Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4"})
# I1…I5 — последовательность тегов специальных пакетов AWG: `<b 0x…>`, `<r 16>`, `<t>`, `<rc 8>`, … (до 8192 знаков)
_ITAG_KEYS: Final = frozenset({"I1", "I2", "I3", "I4", "I5"})
_ITAGS: Final = re.compile(r"(?:<[a-z]{1,3}(?: (?:0x[0-9A-Fa-f]{1,4096}|[0-9]{1,10}))?>){1,64}")
# файлы гостю при живом госте (`guest_put`): имя → (каталог, предел байт, права); других имён нет
GUEST_FILES: Final = {"rep.bin": (VAR_DIR, DB_SIZE_CEIL, 0o600),       # снимок реплики под K — на диск гостя
                      "tg_pool.json": (RUN_DIR, 64 * 1024, 0o644),       # пул адресов Telegram: секретов в нём нет
                      "tg_take": (RUN_DIR, 64, 0o600)}                   # отметка «ставь вебхук»
PSK_NAME: Final = "wireguard_psk.key"                 # общий ключ сервера в каталоге конфигов клона (его читает гость)
# состояние юнита гостя, при котором хранилище можно монтировать заново пустым; прочее — «работает или не узнать»
_IDLE: Final = frozenset({"inactive", "failed"})


def guest_ids() -> tuple[int, int]:
    """uid и gid пользователя гостевого экземпляра; его нет — `failed{why: user}`."""
    try:
        got = pwd.getpwnam(GUEST_USER)
    except KeyError:
        raise ApiError("failed", {"why": USER}) from None
    return got.pw_uid, got.pw_gid


def shared_psk(clone: Clone) -> str | None:
    """Общий ключ сервера по пирам клона: пиров основы заводит её бот, и ключ у них
    один. Ключ один у всех пиров, где он есть, — он; разные или ни одного — `None`
    (не угадываем)."""
    got = {str(p.psk) for p in clone.peers if p.psk}
    return next(iter(got)) if len(got) == 1 else None


def opt_ok(key: str, value: str) -> bool:
    if key in _ITAG_KEYS:
        return len(value) <= 8192 and _ITAGS.fullmatch(value) is not None
    return key in _OBF_KEYS and _OBF.fullmatch(value) is not None


def _dir(path: str) -> str:
    p = Path(path)
    if not p.is_absolute() or len(p.parts) < 3 or ".." in p.parts:
        raise ValueError(f"каталог зоны {path!r}: нужен полный путь не короче двух уровней")
    return str(p)


def render_clone(clone: Clone) -> str:
    """Текст конфига клона — как собирает часть VPN пакета: без хуков и Table,
    пиры ровно те, что названы, у каждого один адрес /32."""
    lines = ["[Interface]", f"Address = {clone.addr}", f"ListenPort = {int(clone.port)}", f"PrivateKey = {clone.priv}"]
    if clone.mtu:
        lines.append(f"MTU = {int(clone.mtu)}")
    for o in clone.opts:
        if not opt_ok(o.key, o.value):
            raise invalid(f"clone.opts.{o.key[:8]}", "shape")
        lines.append(f"{o.key} = {o.value}")
    out = "\n".join(lines)
    for p in clone.peers:
        block = ["[Peer]", f"PublicKey = {p.pub}"]
        if p.psk:
            block.append(f"PresharedKey = {p.psk}")
        block.append(f"AllowedIPs = {p.ip}/32")
        out += "\n\n" + "\n".join(block)
    return out + "\n"


def render_probe(probe: Probe) -> str:
    """Текст конфига зонда — как собирает сервер (`reserve_probe_conf`): свой адрес
    /32, ключ, параметры протокола второй стороны; один пир — ответчик."""
    if _ENDPOINT.fullmatch(probe.endpoint) is None or int(probe.endpoint.rsplit(":", 1)[1]) > 65535:
        raise invalid("probe.endpoint", "shape")
    lines = ["[Interface]", f"Address = {probe.addr}/32", f"PrivateKey = {probe.priv}"]
    for o in probe.opts:
        if not opt_ok(o.key, o.value):
            raise invalid(f"probe.opts.{o.key[:8]}", "shape")
        lines.append(f"{o.key} = {o.value}")
    lines += ["", "[Peer]", f"PublicKey = {probe.peer_pub}"]
    if probe.psk:
        lines.append(f"PresharedKey = {probe.psk}")
    lines += [f"AllowedIPs = {probe.allowed}/32", f"Endpoint = {probe.endpoint}", ""]
    return "\n".join(lines)


def parse_kv(text: str) -> tuple[KvLine, ...]:
    out: list[KvLine] = []
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            key = key.strip()
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", key):
                out.append(KvLine(key, value.strip()[:256]))
    return tuple(out[:64])


class Zone:
    def __init__(self, host: Host, jobs: Jobs, *, scripts: str | None, state: Path, links_dir: str | None = None,
                 awg_bot: str = AWG_BOT, open_dir: str = OPEN_DIR,
                 ids: Callable[[], tuple[int, int]] | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        """`scripts` — каталог скриптов зоны и зондов (с косой чертой); нет — операции
        отказывают `unavailable`. `state` — каталог core для временных файлов (конфиг
        зонда). `links_dir` — каталог сторон постоянных линков шлюзов (по умолчанию из
        окружения `RSV_LINKS_DIR` или умолчание). `awg_bot` — установщик поставки
        (команда процесса открытия), `open_dir` — каталог core в памяти для его входа.
        `ids` — uid и gid пользователя гостевого экземпляра (владелец закладок). `clock` —
        монотонные часы: сколько снятие ждало подъёма."""
        self._host: Final = host
        self._ids: Final = ids if ids is not None else (lambda: guest_ids())   # имя модуля — в момент вызова
        self._jobs: Final = jobs
        self._taking: Final = threading.Lock()        # подъём зоны идёт: от постановки задания до итога
        self._clock: Final = clock
        self._scripts: Final = scripts
        self._tmp: Final = state / "zone"
        self._links: Final = _dir(links_dir or os.environ.get("RSV_LINKS_DIR") or LINKS_DIR_DEFAULT)
        for path in (RUN_DIR, VAR_DIR, STATE_DIR, *QUO_DIRS.values()):
            _dir(path)
        for name in (ZONE, QUO_NS):
            if _NAME.fullmatch(name) is None:
                raise ValueError(f"имя пространства {name!r} не по форме")
        self._opener: Final = Opener(host, scripts=scripts, awg_bot=awg_bot, open_dir=_dir(open_dir), run_dir=RUN_DIR,
                                     var_dir=VAR_DIR, state_dir=STATE_DIR, ids=self._ids)

    # ── чтения ───────────────────────────────────────────────────────────────
    def plan(self, nets: ZoneNets) -> tuple[KvLine, ...]:
        return parse_kv(self._text(["--plan"], self._env(nets), READ_S))

    def status(self, nets: ZoneNets) -> tuple[KvLine, ...]:
        return parse_kv(self._text(["--status"], self._env(nets), READ_S))

    def guest_active(self) -> bool:
        try:
            return self._host.run(["systemctl", "is-active", "--quiet", GUEST_UNIT], timeout=SHOW_S, ok=range(256)).code == 0
        except ApiError:
            return False

    def iface_show(self, iface: IfName) -> tuple[PeerState, ...]:
        return net.iface_show(self._host, ZONE, f"{STATE_DIR}/state.json", iface)

    # ── действия ─────────────────────────────────────────────────────────────
    def link_del(self, iface: IfName) -> bool:
        return net.link_del(self._host, ZONE, iface)

    def shell(self, nets: ZoneNets, channel_port: Port) -> Script:
        return self._run(["--shell"], {**self._env(nets), "GUEST_CHANNEL_PORT": str(int(channel_port))}, SCRIPT_S)

    def store_mount(self, nets: ZoneNets, size_mb: int) -> Script:
        env = self._env(nets)
        if size_mb:
            env["GUEST_STORE_MB"] = str(int(size_mb))
        return self._run(["--store"], env, STORE_S)

    def take(self, nets: ZoneNets, clone: Clone, extras: tuple[Clone, ...], dns: tuple[Addr4, ...],
             upstreams: tuple[Addr4, ...], admin: tuple[Addr4, ...], channel_port: Port | None,
             probe_addr: IfAddr4 | None, probe_port: Port | None, memory_mb: int, store_mb: int) -> Started:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        text = render_clone(clone)                       # форма — до задания и до файлов
        extra_texts = {str(x.name): render_clone(x) for x in extras}
        if len(extra_texts) != len(extras) or str(clone.name) in extra_texts:
            raise invalid("extras", "names")
        env = self._env(nets)
        env.update({"GUEST_IF": str(clone.name), "GUEST_ADDR": str(clone.addr), "GUEST_DNS": " ".join(map(str, dns)),
                    "GUEST_UPSTREAMS": " ".join(map(str, upstreams)), "GUEST_ADMIN": " ".join(map(str, admin)),
                    "GUEST_EXTRA": " ".join(f"{x.name}={x.addr}" for x in extras)})
        if memory_mb:
            env["GUEST_MEMORY_MB"] = str(self._memory_cap(memory_mb))
        if store_mb:
            env["GUEST_STORE_MB"] = str(int(store_mb))
        if channel_port:
            env["GUEST_CHANNEL_PORT"] = str(int(channel_port))
        if probe_addr:
            env["GUEST_PROBE_ADDR"] = str(probe_addr)
            env["GUEST_PROBE_NET"] = str(ipaddress.ip_interface(str(probe_addr)).network)
            if probe_port:
                env["GUEST_PROBE_PORT"] = str(int(probe_port))
        # каталоги раздаются гостю последним шагом: при живом госте он подменял бы звенья путей между
        # обходом и сменой владельца — тем же правилом, что новое хранилище перед процессом открытия
        self._guest_idle()

        psk = shared_psk(clone)

        def work() -> Script:
            try:
                folder = f"{RUN_DIR}/awg"
                self._host.mkdir(folder, mode=0o700)
                ids = self._ids()
                for name, body in extra_texts.items():   # конфиги дополнительных клонов — в хранилище, скрипт поднимет их
                    self._host.place(folder, f"{name}.conf", body.encode("utf-8"), mode=0o600, owner=ids)
                if psk:                                  # общий ключ сервера — гостю: конфиги новых устройств и зонды
                    self._host.place(folder, PSK_NAME, f"{psk}\n".encode("utf-8"), mode=0o600, owner=ids)
                return self._run(["--take"], env, TAKE_S, stdin=text.encode("utf-8"))
            finally:
                self._taking.release()
        # подъём держит отметку от постановки до итога: снятие и стирание зоны ждут его конца
        if not self._taking.acquire(blocking=False):
            raise ApiError("busy", {"why": "job", "kind": "zone"})
        try:
            return Started(self._jobs.start("zone", work))
        except BaseException:
            self._taking.release()
            raise

    def serve(self, nets: ZoneNets, webhook_port: Port | None) -> Script:
        return self._run(["--serve"], {**self._env(nets), "WEBHOOK_PORT": str(int(webhook_port)) if webhook_port else ""},
                         SCRIPT_S)

    def relay(self, nets: ZoneNets, to: str) -> Script:
        if _RELAY.fullmatch(to) is None:
            raise invalid("to", "shape")
        return self._run(["--relay"], {**self._env(nets), "RELAY_TO": to}, SCRIPT_S)

    def relay_flush(self, nets: ZoneNets) -> Script:
        return self._run(["--relay-flush"], self._env(nets), STORE_S)

    def teardown(self, nets: ZoneNets) -> Script:
        return self._run(["--teardown"], self._env(nets), self._after_take("--teardown"))

    def wipe(self, nets: ZoneNets) -> Script:
        return self._run(["--wipe"], self._env(nets), self._after_take("--wipe"))

    def _after_take(self, mode: str) -> float:
        """Срок скрипта снятия или стирания. При идущем подъёме зоны — после его итога: задание
        core не отменяет, а скрипт подъёма, закончив позже снятия, оставил бы поднятой снятую зону.
        Ожидание и скрипт вместе укладываются в срок скрипта (`SCRIPT_S`): вызывающий ждёт ответа
        не дольше, и снятие, идущее после его отказа по сроку, шло бы вперемешку со следующим
        вызовом (стирание вслед за снятием). Скрипту — остаток, не меньше `DROP_MIN_S`; подъём не
        кончился раньше — `busy{why: job}`, зона не тронута, скрипт не запущен."""
        if self._taking.acquire(blocking=False):
            self._taking.release()
            return SCRIPT_S
        log.info("зона %s: идёт подъём зоны — жду его итога", mode)
        started = self._clock()
        if not self._taking.acquire(timeout=TAKE_WAIT_S):
            raise ApiError("busy", {"why": "job", "kind": "zone"})
        self._taking.release()
        left = SCRIPT_S - (self._clock() - started)
        if left < DROP_MIN_S:
            raise ApiError("busy", {"why": "job", "kind": "zone"})
        return left

    def guest_mem(self, nets: ZoneNets, memory_mb: int) -> Script:
        return self._run(["--guest-mem"], {**self._env(nets), "GUEST_MEMORY_MB": str(self._memory_cap(memory_mb))},
                         STORE_S)

    def install_tools(self, names: tuple[Tool, ...]) -> Started:
        want = tuple(dict.fromkeys(n for n in names if n in TOOLS))
        if not want:
            raise invalid("names", "empty")
        try:
            self._host.run(["apt-get", "--version"], timeout=10.0)
        except ApiError as e:
            if e.name == "unavailable":
                raise ApiError("unavailable", {"why": "apt"}) from None
            raise
        env = {"DEBIAN_FRONTEND": "noninteractive"}

        def work() -> Script:
            step, limit = "update", APT_UPDATE_S         # что идёт сейчас: отказ по сроку называет срок этой программы
            try:
                upd = self._host.run(["apt-get", "-q", "update"], timeout=APT_UPDATE_S, env=env, ok=range(256))
                step, limit = "install", APT_S
                done = self._host.run(["apt-get", "-q", "-y", "--no-install-recommends", "install", *want],
                                      timeout=APT_S, env=env, ok=range(256))
            except ApiError as e:
                if e.name == "failed" and e.data.get("why") == "timeout":
                    return Script(False, "apt", f"apt-get {step} не отработал за {int(limit)} с")
                return Script(False, "apt", f"apt-get не запустился: {e.name} {e.data.get('os') or e.data.get('why') or ''}".strip())
            out = (done.out + done.err).strip()
            if done.code != 0:
                head = "списки пакетов не обновились (apt-get update) · " if upd.code != 0 else ""
                return Script(False, "apt", "apt-get: " + head + (tail(out) or f"код {done.code}"))
            return Script(True, " ".join(want), out[-4000:])
        return Started(self._jobs.start("apt", work))

    def guest_start(self) -> None:
        self._host.run(["systemctl", "reset-failed", GUEST_UNIT], timeout=30.0, ok=range(256))
        done = self._host.run(["systemctl", "start", GUEST_UNIT], timeout=UNIT_S, ok=range(256))
        if done.code != 0:
            raise ApiError("failed", {"cmd": "systemctl", "why": "start", "code": done.code, "tail": tail(done.err or done.out)})

    def guest_stop(self) -> None:
        done = self._host.run(["systemctl", "stop", GUEST_UNIT], timeout=UNIT_S, ok=range(256))
        if done.code != 0:
            raise ApiError("failed", {"cmd": "systemctl", "why": "stop", "code": done.code, "tail": tail(done.err or done.out)})

    def guest_put(self, name: GuestFile, data: Fd) -> None:
        try:                                             # дескриптор — свой экземпляр: закрыть при любом исходе
            spec = GUEST_FILES.get(name)
            if spec is None:
                raise invalid("name", "name")
            folder, limit, mode = spec
            ids = self._ids()
            try:
                self._host.place(folder, name, data, mode=mode, owner=ids, limit=limit)
            except OSError as e:
                raise ApiError("failed", {"why": "write", "os": errno_word(e)}) from None
        finally:
            close_all((data,))
        log.info("гостю положен %s", name)

    def _guest_idle(self) -> None:
        """Гость не работает — иначе `busy{why: guest}`, ничего не тронуто. Работает или
        systemd о нём не ответил — одно и то же: монтировать заново хранилище под живым
        гостем или раздавать ему каталоги, пока он в них пишет, нельзя."""
        try:
            got = self._host.run(["systemctl", "is-active", GUEST_UNIT], timeout=SHOW_S, ok=range(256))
            idle = got.out.strip() in _IDLE
        except ApiError:
            idle = False
        if not idle:
            raise ApiError("busy", {"why": GUEST})

    def _store_fresh(self, size_mb: int) -> None:
        """Хранилище гостя — заново пустым (`--store-fresh`): прежний гость мог оставить
        в нём файлы и ссылки, а процесс открытия заполняет его от root. Скрипт сам
        повторяет проверку гостя."""
        done = self._run(["--store-fresh"], {**self._paths(), "GUEST_STORE_MB": str(int(size_mb))}, STORE_S)
        if not done.ok:
            raise ApiError("failed", {"cmd": SCRIPT, "why": "script", "tail": tail(done.out)})

    def _memory_cap(self, memory_mb: int) -> int:
        """Потолок памяти гостя — не выше памяти хоста без запаса для его служб (`memcap`)."""
        return memcap.guest(self._host, memory_mb)

    # ── процесс открытия резерва ─────────────────────────────────────────────
    def open_start(self, data: str, await_k: bool, pkg_bytes: int, db_bytes: int, rep_bytes: int) -> None:
        # размер — тот же, каким агент монтировал хранилище перед запуском: по большей из баз, иначе по пакету
        self._opener.start(data, await_k, pkg_bytes, db_bytes, rep_bytes, guard=self._guest_idle,
                           before=lambda: self._store_fresh(store_mb(db_bytes or pkg_bytes)),
                           cap=lambda mb: memcap.opening(self._host, mb))

    def open_send(self, line: str) -> None:
        self._opener.send(line)

    def open_state(self) -> OpenState:
        return self._opener.state()

    def open_stop(self) -> None:
        self._opener.stop()

    def webhook_cert(self, host: str) -> WebhookCert:
        return self._opener.webhook_cert(host)

    # ── зонды кворума ────────────────────────────────────────────────────────
    def quo_status(self, env: QuoEnv) -> tuple[KvLine, ...]:
        got = self._run_script(QUO_SCRIPT, ["--status"], self._quo_env(env), READ_S)
        if not got.ok:
            raise ApiError("failed", {"cmd": QUO_SCRIPT, "why": "script", "tail": tail(got.out)})
        return parse_kv(got.out)

    def quo_up(self, env: QuoEnv, name: IfName, probe: Probe, port: Port | None) -> Script:
        text = render_probe(probe)                       # форма — до файла и скрипта: ключ на диск только по форме
        script_env = {**self._quo_env(env), "QUO_IF": str(name)}
        if port:
            script_env["QUO_PORT"] = str(int(port))
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        self._host.mkdir(str(self._tmp), mode=0o700)
        # имя файла — на вызов, не на процесс: исполнитель core многопоточный, два зонда подряд не должны делить файл
        path = f"{self._tmp}/probe-{name}-{secrets.token_hex(4)}.conf"
        self._host.write(path, text.encode("utf-8"), mode=0o600)
        try:
            return self._run_script(QUO_SCRIPT, ["--up", path], script_env, SCRIPT_S)
        finally:
            try:
                self._host.remove(path)
            except (ApiError, OSError):
                pass

    def sweep(self) -> None:
        """Старт core: конфиги зондов прежнего процесса (обрыв посреди прогона —
        в них закрытый ключ) — прочь."""
        try:
            names = self._host.names(str(self._tmp))
        except (ApiError, OSError):
            return
        for name in names:
            if name.startswith("probe-") and name.endswith(".conf"):
                try:
                    self._host.remove(f"{self._tmp}/{name}")
                except (ApiError, OSError):
                    pass

    def quo_down(self, env: QuoEnv, name: IfName) -> Script:
        return self._run_script(QUO_SCRIPT, ["--down", str(name)], self._quo_env(env), SCRIPT_S)

    def quo_wipe(self, env: QuoEnv) -> Script:
        return self._run_script(QUO_SCRIPT, ["--wipe"], self._quo_env(env), SCRIPT_S)

    def _quo_env(self, env: QuoEnv) -> dict[str, str]:
        return {"QUO_NS": QUO_NS, "QUO_CONF_DIR": QUO_DIRS[env.role], "QUO_PORT": str(int(env.port))}

    # ── хост ─────────────────────────────────────────────────────────────────
    def _paths(self) -> dict[str, str]:
        return {"RSV_ZONE": ZONE, "RSV_RUN": RUN_DIR, "RSV_VAR": VAR_DIR, "RSV_STATE_DIR": STATE_DIR,
                "RSV_LINKS_DIR": self._links}

    def _env(self, nets: ZoneNets) -> dict[str, str]:
        return {**self._paths(), "ZONE_CIDR": str(nets.zone_cidr), "ZONE_RF_CIDR": str(nets.rf_cidr),
                "ZONE_TG_CIDR": str(nets.tg_cidr), "ZONE_POOL": str(nets.pool), "RF_TABLE": str(int(nets.rf_table))}

    def _text(self, args: list[str], env: Mapping[str, str], timeout: float) -> str:
        got = self._run(args, env, timeout)
        if not got.ok:
            raise ApiError("failed", {"cmd": SCRIPT, "why": "script", "tail": tail(got.out)})
        return got.out

    def _run(self, args: list[str], env: Mapping[str, str], timeout: float, stdin: bytes | None = None) -> Script:
        return self._run_script(SCRIPT, args, env, timeout, stdin)

    def _run_script(self, script: str, args: list[str], env: Mapping[str, str], timeout: float,
                    stdin: bytes | None = None) -> Script:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        try:
            done = self._host.run([self._scripts + script, *args], timeout=timeout, env=env, stdin=stdin, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                what = "скрипт зоны" if script == SCRIPT else "скрипт зондов"
                return Script(False, "", f"{what} {args[0]} не отработал за {int(timeout)} с")
            raise
        out = (done.out + done.err).strip()
        for line in out.splitlines():
            if line.startswith("ВНИМАНИЕ") and done.code == 0:
                log.warning("%s %s: %s", "зона" if script == SCRIPT else "зонды", args[0], line)
        how = next((ln.strip()[:64] for ln in reversed(out.splitlines()) if ln.strip()), "") if done.code == 0 else ""
        return Script(done.code == 0, how, out[-4000:])
