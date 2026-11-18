"""ops.py — исполнение операций модуля zone.

Действия над зоной — режимы скрипта зоны (`script.py`), исходом `Ran`; подъём клона и
пакеты зоны — заданиями (`zone`, `apt`). Чтения — `state.py`, стороны линков и счётчики
интерфейсов зоны — `links.py`, юнит и файлы гостя — `guestunit.py`, процесс открытия —
`opener.py`, зонды кворума — `quo/`. Секретное (ключи клона) идёт скрипту вводом и в
файлы хранилища гостя (0600), в аргументы и журнал не попадает.

Подъём зоны держит отметку от постановки задания до его итога: снятие и стирание зоны
ждут его конца — задание служба хоста не отменяет, а скрипт подъёма, закончив позже
снятия, оставил бы поднятой снятую зону.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import threading
import time
from typing import Callable, Final, Mapping

from awgbot.common import timeouts
from awgbot.core.job.model import JobHow, Started
from awgbot.core.link.model import Conf
from awgbot.core.model import Ran
from awgbot.core.os import scriptout
from awgbot.core.os.host import Host, errno_word, tail
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.core.zone import memcap
from awgbot.core.zone._res import CLONE_DIR, PSK_NAME, RUN_DIR
from awgbot.core.zone.confs import render_clone, render_probe, shared_psk
from awgbot.core.zone.guestunit import GuestUnit
from awgbot.core.zone.links import Links
from awgbot.core.zone.model import (TAKE_S, TOOLS_S, Clone, GuestFile, GuestRead, GuestSizes, OpenState, PeerState,
                                    Plan, Probe, QuoEnv, QuoHow, QuoState, QuoUpHow, StoreHow, Tool, WebhookCert,
                                    ZoneHow, ZoneLive, ZoneNets, ZoneState)
from awgbot.core.zone.model import store_mb as store_size_mb
from awgbot.core.zone.opener import Opener
from awgbot.core.zone.quo.probe import Probes
from awgbot.core.zone.script import ZoneScript
from awgbot.core.zone.state import Reads
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Addr4, Fd, IfAddr4, IfName, Port

log = logging.getLogger("awgbot.core")

SCRIPT_S: Final = timeouts.LOCAL_SCRIPT - 10.0        # режимы класса «скрипт»: ответ успевает уйти
STORE_S: Final = timeouts.LOCAL_APPLY - 10.0          # режимы класса «применение»
QUO_READ_S: Final = 30.0                              # состояние зондов: класс «применение»
# снятие и стирание зоны после ожидания подъёма: скрипту — не меньше. Снятие — остановка гостя (у его юнита
# TimeoutStopSec=30), резолвера и наблюдения, затем интерфейсы, правила и файлы — секунды; 50 с — с запасом
DROP_MIN_S: Final = 50.0
# ожидание идущего подъёма и скрипт снятия вместе — не дольше срока скрипта: ответ успевает уйти
TAKE_WAIT_S: Final = SCRIPT_S - DROP_MIN_S
APT_CHECK_S: Final = 10.0
APT_UPDATE_S: Final = 300.0
APT_S: Final = float(TOOLS_S) - APT_UPDATE_S          # вместе со списками — в сроке задания `apt`
_RELAY: Final = re.compile(r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}:[1-9][0-9]{0,4}")
_MEM_WORD: Final = re.compile(r"[0-9]{1,6}M")
_DONE: Final[Mapping[str, ZoneHow]] = {"ok": "done"}
_JOB_DONE: Final[Mapping[str, JobHow]] = {"ok": "done"}
_STORES: Final[Mapping[str, StoreHow]] = {"tmpfs-noswap": "tmpfs-noswap", "ramfs": "ramfs"}


class Zone:
    def __init__(self, host: Host, jobs: Jobs, *, script: ZoneScript, reads: Reads, links: Links, guest: GuestUnit,
                 opener: Opener, probes: Probes, quo_dirs: Mapping[str, str], scale: float = 1.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """`quo_dirs` — каталог конфигов зондов по роли; `scale` — множитель сроков процесса
        (ожидание подъёма зоны); `clock` — монотонные часы."""
        self._host: Final = host
        self._jobs: Final = jobs
        self._script: Final = script
        self._reads: Final = reads
        self._links: Final = links
        self._guest: Final = guest
        self._opener: Final = opener
        self._quo: Final = probes
        self._quo_dirs: Final = dict(quo_dirs)
        self._scale: Final = scale
        self._clock: Final = clock
        self._taking: Final = threading.Lock()        # подъём зоны идёт: от постановки задания до итога

    # ── чтения ───────────────────────────────────────────────────────────────
    def plan(self, nets: ZoneNets) -> Plan:
        return self._reads.plan(nets)

    def state(self) -> ZoneState:
        return self._reads.state()

    def live(self, nets: ZoneNets) -> ZoneLive:
        return self._reads.live(nets)

    def iface_show(self, iface: IfName) -> tuple[PeerState, ...]:
        return self._links.iface_show(iface)

    def guest_sizes(self) -> GuestSizes:
        return self._reads.guest_sizes()

    def guest_get(self, name: GuestRead) -> Fd:
        return self._reads.guest_get(name)

    # ── стороны постоянных линков слотов ─────────────────────────────────────
    def link_put(self, iface: IfName, conf: Conf) -> bool:
        return self._links.link_put(iface, conf)

    def link_del(self, iface: IfName) -> bool:
        return self._links.link_del(iface)

    # ── действия над зоной ───────────────────────────────────────────────────
    def shell(self, nets: ZoneNets, channel_port: Port) -> Ran[ZoneHow]:
        env = {**self._script.env(nets), "GUEST_CHANNEL_PORT": str(int(channel_port))}
        return self._script.ran("--shell", env, SCRIPT_S, _DONE)

    def store_mount(self, nets: ZoneNets, size_mb: int) -> Ran[StoreHow]:
        env = self._script.env(nets)
        if size_mb:
            env["GUEST_STORE_MB"] = str(int(size_mb))
        return self._script.ran("--store", env, STORE_S, _STORES)

    def take(self, nets: ZoneNets, clone: Clone, extras: tuple[Clone, ...], dns: tuple[Addr4, ...],
             upstreams: tuple[Addr4, ...], admin: tuple[Addr4, ...], channel_port: Port | None,
             probe_addr: IfAddr4 | None, probe_port: Port | None, memory_mb: int, store_mb: int) -> Started:
        self._script.present()
        text = render_clone(clone)                       # форма — до задания и до файлов
        extra_texts = {str(x.name): render_clone(x) for x in extras}
        if len(extra_texts) != len(extras) or str(clone.name) in extra_texts:
            raise invalid("extras", "names")
        env = self._script.env(nets)
        env.update({"GUEST_IF": str(clone.name), "GUEST_ADDR": str(clone.addr), "GUEST_DNS": " ".join(map(str, dns)),
                    "GUEST_UPSTREAMS": " ".join(map(str, upstreams)), "GUEST_ADMIN": " ".join(map(str, admin)),
                    "GUEST_EXTRA": " ".join(f"{x.name}={x.addr}" for x in extras)})
        if memory_mb:
            env["GUEST_MEMORY_MB"] = str(memcap.guest(self._host, memory_mb))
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
        self._guest.idle()
        psk = shared_psk(clone)

        def work() -> Outcome[None]:
            try:
                return Outcome(self._take(env, text, extra_texts, psk))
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

    def _take(self, env: Mapping[str, str], text: str, extras: Mapping[str, str], psk: str | None) -> Ran[JobHow]:
        """Работа задания `zone`: конфиги дополнительных клонов и общий ключ сервера — в
        хранилище гостя закладкой (скрипт поднимет клоны из них), затем режим `--take` с
        конфигом клона вводом. Пользователя гостя нет — `no_user`; файл не лёг — `guest_put`."""
        try:
            ids = self._guest.ids()
        except ApiError:
            return scriptout.refused("no_user")
        folder = f"{RUN_DIR}/{CLONE_DIR}"
        try:
            self._host.mkdir(folder, mode=0o700)
            for name, body in extras.items():
                self._host.place(folder, f"{name}.conf", body.encode("utf-8"), mode=0o600, owner=ids)
            if psk:                                      # общий ключ сервера — гостю: конфиги новых устройств и зонды
                self._host.place(folder, PSK_NAME, f"{psk}\n".encode("utf-8"), mode=0o600, owner=ids)
        except OSError as e:
            return scriptout.refused("guest_put", text=errno_word(e))
        return self._script.ran("--take", env, float(TAKE_S), _JOB_DONE, stdin=text.encode("utf-8"))

    def serve(self, nets: ZoneNets, webhook_port: Port | None) -> Ran[ZoneHow]:
        env = {**self._script.env(nets), "WEBHOOK_PORT": str(int(webhook_port)) if webhook_port else ""}
        return self._script.ran("--serve", env, SCRIPT_S, _DONE)

    def relay(self, nets: ZoneNets, to: str) -> Ran[ZoneHow]:
        if _RELAY.fullmatch(to) is None or int(to.rsplit(":", 1)[1]) > 65535:
            raise invalid("to", "shape")
        return self._script.ran("--relay", {**self._script.env(nets), "RELAY_TO": to}, SCRIPT_S, _DONE)

    def relay_flush(self, nets: ZoneNets) -> Ran[ZoneHow]:
        return self._script.ran("--relay-flush", self._script.env(nets), STORE_S, _DONE)

    def teardown(self, nets: ZoneNets) -> Ran[ZoneHow]:
        return self._script.ran("--teardown", self._script.env(nets), self._after_take("--teardown"), _DONE)

    def wipe(self, nets: ZoneNets) -> Ran[ZoneHow]:
        return self._script.ran("--wipe", self._script.env(nets), self._after_take("--wipe"), _DONE)

    def _after_take(self, mode: str) -> float:
        """Срок скрипта снятия или стирания. При идущем подъёме зоны — после его итога.
        Ожидание и скрипт вместе укладываются в срок скрипта (`SCRIPT_S`): вызывающий ждёт ответа
        не дольше, и снятие, идущее после его отказа по сроку, шло бы вперемешку со следующим
        вызовом. Скрипту — остаток, не меньше `DROP_MIN_S`; подъём не кончился раньше —
        `busy{why: job}`, зона не тронута, скрипт не запущен. Ожидание идёт в масштабе сроков
        процесса, как и сроки программ у хоста."""
        self._script.present()
        if self._taking.acquire(blocking=False):
            self._taking.release()
            return SCRIPT_S
        log.info("зона %s: идёт подъём зоны — жду его итога", mode)
        started = self._clock()
        if not self._taking.acquire(timeout=TAKE_WAIT_S * self._scale):
            raise ApiError("busy", {"why": "job", "kind": "zone"})
        self._taking.release()
        left = SCRIPT_S - (self._clock() - started) / self._scale
        if left < DROP_MIN_S:
            raise ApiError("busy", {"why": "job", "kind": "zone"})
        return left

    def guest_mem(self, nets: ZoneNets, memory_mb: int) -> Ran[ZoneHow]:
        env = {**self._script.env(nets), "GUEST_MEMORY_MB": str(memcap.guest(self._host, memory_mb))}

        def mem(word: str) -> ZoneHow | None:
            return "done" if _MEM_WORD.fullmatch(word) else None
        return self._script.ran("--guest-mem", env, STORE_S, mem)

    def install_tools(self, names: tuple[Tool, ...]) -> Started:
        want = tuple(dict.fromkeys(names))
        if not want:
            raise invalid("names", "empty")
        try:
            self._host.run(["apt-get", "--version"], timeout=APT_CHECK_S)
        except ApiError as e:
            if e.name == "unavailable":
                raise ApiError("unavailable", {"why": "apt"}) from None
            raise
        env = {"DEBIAN_FRONTEND": "noninteractive"}

        def work() -> Outcome[None]:
            # программа не запустилась или снята по сроку — исход по правилу реестра заданий
            upd = self._host.run(["apt-get", "-q", "update"], timeout=APT_UPDATE_S, env=env, ok=range(256))
            done = self._host.run(["apt-get", "-q", "-y", "--no-install-recommends", "install", *want],
                                  timeout=APT_S, env=env, ok=range(256))
            text = "\n".join(x for x in ((upd.err if upd.code else ""), done.out, done.err) if x)
            if done.code != 0:
                return Outcome(scriptout.refused("pkg_install", text=text))
            ran: Ran[JobHow] = scriptout.ok("done", text=tail(done.out))
            return Outcome(ran)
        return Started(self._jobs.start("apt", work))

    # ── юнит и файлы гостевого экземпляра ────────────────────────────────────
    def guest_start(self) -> None:
        self._guest.start()

    def guest_stop(self) -> None:
        self._guest.stop()

    def guest_active(self) -> bool:
        return self._guest.active()

    def guest_put(self, name: GuestFile, data: Fd) -> None:
        self._guest.put(name, data)

    # ── процесс открытия резерва ─────────────────────────────────────────────
    def open_start(self, data: str, await_k: bool, pkg_bytes: int, db_bytes: int, rep_bytes: int) -> None:
        # размер — тот же, каким агент монтировал хранилище перед запуском: по большей из баз, иначе по пакету
        self._opener.start(data, await_k, pkg_bytes, db_bytes, rep_bytes, guard=self._guest.idle,
                           before=lambda: self._store_fresh(store_size_mb(db_bytes or pkg_bytes)),
                           cap=lambda mb: memcap.opening(self._host, mb))

    def _store_fresh(self, size_mb: int) -> None:
        """Хранилище гостя — заново пустым (`--store-fresh`): прежний гость мог оставить в нём
        файлы и ссылки, а процесс открытия заполняет его от root. Скрипт сам повторяет проверку
        гостя: работает — `busy{why: guest}`; иной отказ — `failed{why: store}`."""
        env = {**self._script.paths(), "GUEST_STORE_MB": str(int(size_mb))}
        got: Ran[StoreHow] = self._script.ran("--store-fresh", env, STORE_S, _STORES)
        if got.end == "ok":
            return
        if got.why == "guest_busy":
            raise ApiError("busy", {"why": "guest"})
        raise ApiError("failed", {"why": "store", "detail": got.text})

    def open_send(self, line: str) -> None:
        self._opener.send(line)

    def open_state(self) -> OpenState:
        return self._opener.state()

    def open_stop(self) -> None:
        self._opener.stop()

    def webhook_cert(self, host: str) -> WebhookCert:
        return self._opener.webhook_cert(host)

    # ── зонды кворума: каталог конфигов — по роли, порт ответчика — свой или названной линии ──
    def quo_state(self, env: QuoEnv) -> QuoState:
        return self._quo.status(self._quo_dirs[env.role], QUO_READ_S)

    def quo_up(self, env: QuoEnv, name: IfName, probe: Probe, port: Port | None) -> Ran[QuoUpHow]:
        text = render_probe(probe)                       # форма — до хоста: ключ на диск только по форме
        line_port = int(port) if port else int(env.port)
        return self._quo.up(self._quo_dirs[env.role], line_port, str(name), text, SCRIPT_S)

    def quo_down(self, env: QuoEnv, name: IfName) -> Ran[QuoHow]:
        return self._quo.down(self._quo_dirs[env.role], int(env.port), str(name), SCRIPT_S)

    def quo_wipe(self, env: QuoEnv) -> Ran[QuoHow]:
        return self._quo.wipe(self._quo_dirs[env.role], SCRIPT_S)
