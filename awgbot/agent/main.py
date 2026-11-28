"""main.py — процесс агента: `python -m awgbot agent` (юнит `awg-agent.service`, пользователь awg-agent).

Где что лежит, говорит юнит окружением — конфигурацию установки прежних выпусков агент не читает:
    AWG_AGENT_ROLE       роль хоста: server | gateway                       (обязательна)
    AWG_AGENT_SOCK       сокет агента                                       /run/awg-agent/agent.sock
    AWG_AGENT_CORE_SOCK  сокет службы хоста                                 /run/awg-core/core.sock
    AWG_AGENT_DATA       каталог данных агента (база, метки установщика)    /var/lib/awg-bot
    AWG_AGENT_ETC        каталог частей (файлы настроек, секреты агента)    /etc/awg-bot
    AWG_AGENT_BOT_UID    пользователь бота                                  uid пользователя awg-bot
    AWG_AGENT_SOCK_GID   группа файла сокета                                основная группа пользователя бота
Каталог данных по умолчанию — тот же, что у службы хоста (`AWG_CORE_AGENT_DATA`): она пишет туда метки
агента; каталог частей — родитель её `AWG_CORE_AGENT_CONF`. Пользователь бота — не root (root на сокете —
терминал) и не пользователь агента: бот под ним читал бы базу агента напрямую, мимо правил доступа.
Пользователя бота на хосте нет и uid не назван — класса `bot` нет, сокет открыт только терминалу. Файл сокета —
в основной группе пользователя бота: бота в группу агента не включают (членство открыло бы ему файлы агента), а
без группы бот до сокета не дотянется; пользователя бота нет в учётных записях и группа не названа — группа
процесса. Роль умолчания не имеет: набор модулей и их таблицы у ролей разные, и угаданная роль построила бы не ту базу.

Порядок старта: журнал; окружение (дальше отпечаток поставки — до любой работы с файлами) (негодное — код 2, ничего не создано); настройки с объявлениями роли;
база и её схема (пустая — создаётся, иначе шаги схемы; база прежней линии — отказ); очередь событий, часы,
планировщик; служба хоста — ждать, пока примет привет (части обновляются по очереди); сборка роли; подписка
действий «после доставки», такты и задачи; шаги старта до сокета; сокет; шаги старта после сокета и снятие
метки установки (у шлюза — если шаг первого старта прошёл); замечания при запуске; планировщик — последним: такты `at_start` и долгие задачи идут после
всех шагов старта. Остановка по SIGTERM и SIGINT — в обратном порядке: планировщик (задачи получают `stop`),
сокет, начатые обновления адаптера канала, клиент службы хоста, база.

Сигнал во время старта: следующая фаза не начинается, поднятое останавливается, код 0.

Коды выхода: 0 — остановлен по сигналу; 1 — не поднялся либо служба хоста не пускает агента (причина строкой);
2 — окружение задано неверно.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import pwd
import signal
import sys
import threading
from dataclasses import dataclass
from datetime import tzinfo
from pathlib import Path
from typing import Any, Callable, Final, Mapping

from awgbot.agent import acks, roles, serve as agent_serve
from awgbot.agent.gw.join.build import FIRST_START
from awgbot.agent.kernel import migrate, schema, starts
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.conf import Files
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Queue
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.host.client import PART as HOST_PART, VIA as HOST_VIA
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.kernel.sched import TASK_STOP_S, Scheduler, SkipLog, own_jobs
from awgbot.agent.kernel.wiring import Base, ModuleDef, Role
from awgbot.agent.roles import gateway as gateway_role, server as server_role
from awgbot.agent.settings import model as settings_model
from awgbot.common import log as reqlog, timeouts
from awgbot.common.clock import show_zone
from awgbot.proto import hello
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.sync import SyncClient

log = logging.getLogger("awgbot.agent")

ROLES: Final[tuple[Role, ...]] = ("server", "gateway")
CORE_SOCK: Final = "/run/awg-core/core.sock"
DATA_DIR: Final = "/var/lib/awg-bot"
ETC_DIR: Final = "/etc/awg-bot"
DB_FILE: Final = "bot.db"                        # так базу читают скрипты обновления и отката и так она лежит в копии
FRESH: Final = ".fresh-install"                  # метка установщика: база этого старта — первой установки
BOT_USER: Final = "awg-bot"
ID_LIMIT: Final = 2 ** 32 - 1                    # uid_t и gid_t; (uid_t)-1 — «нет такого», chown его пропускает
QUEUE_OWNER: Final = "notify.eventq"             # строки очереди пишутся под модулем подписчиков


class NotUp(Exception):
    """Агент не поднялся: причина словами (код выхода 1)."""


class Barred(NotUp):
    """Служба хоста отвергла привет агента не временной причиной — это ошибка установки, ожидание её не
    исправит (код выхода 1, строка — сама причина)."""


@dataclass(frozen=True)
class Settings:
    role: Role
    sock: str
    core_sock: str
    data: Path
    etc: Path
    bot_uid: int | None
    sock_gid: int | None


def _full(key: str, value: str) -> str:
    if not value.startswith("/") or os.path.normpath(value) != value.rstrip("/") or "\0" in value:
        raise ValueError(f"{key}: нужен полный путь, а не {value!r}")
    return value.rstrip("/") or "/"


def _number(env: Mapping[str, str], key: str) -> int | None:
    raw = env.get(key)
    if raw is None:
        return None
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 10 or int(raw) >= ID_LIMIT:
        raise ValueError(f"{key}: нужно число, а не {raw!r}")
    return int(raw)


def _role(raw: str | None) -> Role:
    for role in ROLES:
        if raw == role:
            return role
    if raw is None:
        raise ValueError(f"AWG_AGENT_ROLE: нужна роль хоста ({' или '.join(ROLES)}), а она не задана")
    raise ValueError(f"AWG_AGENT_ROLE: нужна роль хоста ({' или '.join(ROLES)}), а не {raw!r}")


def _bot(env: Mapping[str, str]) -> tuple[int | None, int | None, str]:
    """Пользователь бота: uid, его основная группа (нет в учётных записях — `None`) и чем он назван в отказе —
    переменной или, если найден по имени, именем пользователя."""
    uid = _number(env, "AWG_AGENT_BOT_UID")
    if uid is None:
        try:
            entry = pwd.getpwnam(BOT_USER)
        except KeyError:
            return None, None, ""
        return entry.pw_uid, entry.pw_gid, f"пользователь {BOT_USER}"
    try:
        gid: int | None = pwd.getpwuid(uid).pw_gid
    except KeyError:
        gid = None
    return uid, gid, "AWG_AGENT_BOT_UID"


def settings(env: Mapping[str, str]) -> Settings:
    """Окружение юнита → настройки процесса; негодное значение — `ValueError` со словом переменной."""
    role = _role(env.get("AWG_AGENT_ROLE"))
    uid, bot_gid, named = _bot(env)
    if uid == 0:
        raise ValueError(f"{named}: бот не работает от root — root на сокете агента терминал")
    if uid == os.geteuid():
        raise ValueError(f"{named}: бот не работает от пользователя агента")
    gid = _number(env, "AWG_AGENT_SOCK_GID")
    return Settings(role=role,
                    sock=_full("AWG_AGENT_SOCK", env.get("AWG_AGENT_SOCK", agent_serve.SOCK)),
                    core_sock=_full("AWG_AGENT_CORE_SOCK", env.get("AWG_AGENT_CORE_SOCK", CORE_SOCK)),
                    data=Path(_full("AWG_AGENT_DATA", env.get("AWG_AGENT_DATA", DATA_DIR))),
                    etc=Path(_full("AWG_AGENT_ETC", env.get("AWG_AGENT_ETC", ETC_DIR))),
                    bot_uid=uid, sock_gid=bot_gid if gid is None else gid)


# ── ядро процесса ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class _Core:
    defs: tuple[ModuleDef, ...]
    files: Files
    kernel: Kernel
    created: bool                                # база создана этим стартом
    clock: Clock
    queue: Queue
    sched: Scheduler
    base: Base


class _Engine:
    """Исполнитель расписания — APScheduler в поясе показа установки. Пояс известен только после первой
    сверки настроек (шаг старта `settings.load`), а такты регистрируются до шагов старта, поэтому задания
    до старта копятся (то же имя — заменяет прежнее) и ставятся при старте; поставленные после него
    (пересчёт расписания) идут сразу. Замок: пересчёт по правке настройки приходит из другого потока и
    во время старта — без замка задание, дописанное между перекладкой и подменой, терялось бы молча."""

    def __init__(self, zone: Callable[[], tzinfo]) -> None:
        self._zone: Final = zone
        self._lock: Final = threading.Lock()
        self._held: list[tuple[Callable[[], None], str, dict[str, Any]]] = []
        self._real: Any = None

    @property
    def running(self) -> bool:
        with self._lock:
            return self._real is not None and bool(self._real.running)

    def add_job(self, func: Callable[[], None], trigger: str, **kw: Any) -> None:
        with self._lock:
            if self._real is None:
                self._held = [h for h in self._held if h[2].get("id") != kw.get("id")] + [(func, trigger, kw)]
            else:
                self._real.add_job(func, trigger, **kw)

    def remove_job(self, job_id: str) -> None:
        with self._lock:
            if self._real is None:
                self._held = [h for h in self._held if h[2].get("id") != job_id]
                return
            with contextlib.suppress(LookupError):       # JobLookupError — наследник KeyError
                self._real.remove_job(job_id)

    def start(self) -> None:
        from apscheduler.events import EVENT_JOB_SUBMITTED
        from apscheduler.schedulers.background import BackgroundScheduler
        skips = SkipLog(logging.getLogger("apscheduler.scheduler"))
        real = BackgroundScheduler(timezone=self._zone(), logger=skips)
        real.add_listener(skips.submitted, EVENT_JOB_SUBMITTED)
        with self._lock:
            for func, trigger, kw in self._held:
                real.add_job(func, trigger, **kw)
            self._held.clear()
            self._real = real
            real.start()

    def shutdown(self, wait: bool = False) -> None:
        with self._lock:
            real = self._real
        if real is not None:                             # вне замка: ожидание хода не держит пересчёт
            real.shutdown(wait=wait)


def _schema(kernel: Kernel, found: tuple[ModuleDef, ...]) -> bool:
    """Схема базы: таблиц нет — создать целиком (ответ `True`), иначе шаги схемы 5.x."""
    tables = schema.collect(found)
    if kernel.conn().execute("SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1").fetchone() is None:
        with kernel.tx(immediate=True):
            schema.create(kernel.conn(), tables)
        kernel.rehook()
        return True
    migrate.run(kernel, schema=tuple(s for t in tables for s in t.statements))
    return False


def _open(conf: Settings) -> _Core:
    found = roles.defs(conf.role)
    files = Files(conf.etc)
    files.declare(settings_model.collect(tuple(d.model for d in found)))
    kernel = Kernel(conf.data / DB_FILE)
    try:
        created = _schema(kernel, found)
    except Exception as e:                           # noqa: BLE001 — база не открылась: что бы ни отказало, процесс не поднят
        kernel.close()
        raise NotUp(f"база агента {conf.data / DB_FILE}: {e}") from None
    clock = Clock()
    queue = Queue(kernel, clock=clock, owner=QUEUE_OWNER)
    sched = Scheduler(_Engine(lambda: show_zone(files.tz(), STORE_TZ)), files,
                      grace_every=settings_model.GRACE_INTERVAL_S, grace_cron=settings_model.GRACE_CRON_S,
                      monitor=settings_model.MONITOR_MINUTES, role=conf.role, clock=clock)
    sched.layers(roles.ORDER[conf.role])
    # ключи ядра объявляет модуль `settings` своими — их владелец он же
    sched.key_owners({s.key: d.name for d in found for s in getattr(d.model, "SETTINGS", ())})
    base = Base(conf.role, kernel, clock, queue.emitter, files, sched.timer(), call_actor)
    return _Core(found, files, kernel, created, clock, queue, sched, base)


def _assemble(conf: Settings, core: _Core, host: HostClient) -> roles.Assembled:
    marker = conf.data / FRESH
    site = roles.Site(queue=core.queue, files=core.files, setting_changed=core.sched.setting_changed,
                      data_dir=conf.data, conf_dir=conf.etc, fresh=lambda: core.created or marker.exists())
    build = server_role.server if conf.role == "server" else gateway_role.gateway
    try:
        return build(core.base, host, site)
    except Exception as e:                           # noqa: BLE001 — роль не собрана: причина строкой, не трассой
        raise NotUp(f"роль {conf.role} не собрана: {e}") from None


def _register(core: _Core, built: roles.Assembled, idem: DbIdem, actions: ActionLog) -> None:
    """Действия «после доставки», такты модулей и ядра, долгие задачи, коммиты ядра — планировщику."""
    histories = schema.histories(core.defs)

    def purge_histories() -> int:
        years = core.files.get(settings_model.RETENTION_YEARS)
        return sum(schema.purge_histories(core.kernel, histories, years, clock=core.clock).values())
    try:
        acks.wire(core.queue, built)
        core.sched.writes_by(built.writes.get())
        own = own_jobs(actions, idem, core.queue, days=lambda: core.files.get(settings_model.ACTION_LOG_DAYS),
                       histories=purge_histories)
        core.sched.add_all(tuple(j for m in built.modules for j in m.jobs) + own)
        core.sched.tasks(tuple(t for m in built.modules for t in m.tasks))
    except Exception as e:                           # noqa: BLE001 — то же: роль не собрана
        raise NotUp(f"роль {built.role} не собрана: {e}") from None
    core.kernel.on_commit(core.sched.committed)


async def _steps(built: roles.Assembled, *, after_listen: bool) -> frozenset[str]:
    """Шаги старта группы; ответ — шаги, которые не прошли (не `fatal`)."""
    try:
        return await asyncio.to_thread(starts.run, built.modules, after_listen=after_listen)
    except Exception as e:                               # дошёл только отказ шага с `fatal`
        raise NotUp(f"шаг старта не прошёл: {e}") from e


def _unmark(marker: Path) -> None:
    try:
        marker.unlink(missing_ok=True)
    except OSError as e:
        log.warning("метка установки %s не снята: %s", marker, e)


# ── служба хоста ─────────────────────────────────────────────────────────────

def _greet(path: str) -> None:
    """Проба службы хоста: соединение и привет; отказ — `RemoteError`."""
    probe = SyncClient(path, part=HOST_PART, via=HOST_VIA)
    try:
        probe.greet()
    finally:
        probe.close()


async def _pause(stop: asyncio.Event, seconds: float) -> bool:
    """Ждать `seconds` секунд или остановки; `True` — пришла остановка."""
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except TimeoutError:
        return False
    return True


def _kind(e: RemoteError) -> str:
    """Вид отказа строкой журнала: код, причина и краткий текст ОС — по нему отказ в правах отличим от
    службы, которая ещё не поднялась."""
    kind = " ".join(str(w) for w in (e.name, e.data.get("why", "")) if w)
    said = str(e.data.get("os", "")).strip()
    return f"{kind}: {said}" if said else kind


async def _reach(path: str, stop: asyncio.Event) -> bool:
    """Ждать, пока служба хоста примет привет (её нет на сокете, не принимает соединение, отказала версией —
    части обновляются по очереди); отступ от `LOCAL_RETRY_FIRST` до `LOCAL_RETRY_LAST`, строка журнала — раз на
    вид отказа. Отказ `denied` (класс процесса не пускают) ожиданием не проходит — `Barred`. `False` — пришла
    остановка."""
    pause, told = timeouts.LOCAL_RETRY_FIRST, set()
    while not stop.is_set():
        try:
            await asyncio.to_thread(_greet, path)
        except RemoteError as e:
            kind = _kind(e)
            if e.name == "denied":
                raise Barred(f"служба хоста не пускает агента: {kind}") from None
            if kind not in told:
                told.add(kind)
                log.warning("служба хоста на %s не отвечает (%s) — жду", path, kind)
        else:
            if told:
                log.info("служба хоста на связи")
            return True
        if await _pause(stop, pause):
            break
        pause = min(pause * 2, timeouts.LOCAL_RETRY_LAST)
    return False


# ── процесс ──────────────────────────────────────────────────────────────────

async def serve(conf: Settings, stop: asyncio.Event) -> None:
    """Поднять агента и держать до `stop`. Не поднялся — `NotUp` (или `OSError` каталога сокета); всё, что
    успело подняться, остановлено в обратном порядке."""
    await asyncio.to_thread(hello.fingerprint)          # до остальной работы: отпечаток — кода в памяти, не на диске
    async with contextlib.AsyncExitStack() as later:
        core = await asyncio.to_thread(_open, conf)
        later.callback(core.kernel.close)
        if not await _reach(conf.core_sock, stop):
            return
        host = HostClient.connect(conf.core_sock)
        later.callback(host.close)
        built = await asyncio.to_thread(_assemble, conf, core, host)
        if stop.is_set():
            return
        idem, actions = DbIdem(core.kernel), ActionLog(core.kernel, target_of=built.guard.target_of)
        _register(core, built, idem, actions)
        failed = await _steps(built, after_listen=False)
        if stop.is_set():
            return
        if conf.bot_uid is None:
            log.warning("пользователя бота %s нет: сокет агента открыт только терминалу", BOT_USER)
        seat = agent_serve.Seat(built)
        later.push_async_callback(seat.drain, float(TASK_STOP_S))
        listener = agent_serve.listener(built, bot_uid=conf.bot_uid, idem=idem, log=actions, seat=seat,
                                        path=conf.sock, group=conf.sock_gid)
        await listener.start()
        later.push_async_callback(listener.close)
        log.info("агент слушает %s", conf.sock)
        failed |= await _steps(built, after_listen=True)
        # метку читает шаг первого старта шлюза; не прошёл — метка ждёт следующего старта, иначе отметки
        # первого запуска не будет вовсе: «база создана этим стартом» живёт только в памяти процесса
        if FIRST_START not in failed:
            _unmark(conf.data / FRESH)
        if stop.is_set():
            return
        await asyncio.to_thread(starts.remarks, built.modules, core.queue.emitter)
        if stop.is_set():
            return
        # остановка — в стек до старта: старт запускает поток и задачи раньше исполнителя, и отказ исполнителя
        # не должен оставить их без `stop`
        later.push_async_callback(asyncio.to_thread, core.sched.stop)
        core.sched.start()
        await stop.wait()
    log.info("агент остановлен")


async def _run(conf: Settings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await serve(conf, stop)


def _journal() -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(reqlog.RequestFilter())
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s%(req)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    # исполнитель расписания пишет на INFO две строки на каждый ход такта; пропуски хода сводит `SkipLog`
    # своим журналом, и он этим уровнем не глушится
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


def main() -> int:
    _journal()
    try:
        conf = settings(os.environ)
    except ValueError as e:
        print(f"[awg-agent] {e}", file=sys.stderr)
        return 2
    try:
        asyncio.run(_run(conf))
    except Barred as e:
        print(f"[awg-agent] {e}", file=sys.stderr)
        return 1
    except (NotUp, OSError) as e:
        print(f"[awg-agent] не поднялся: {e}", file=sys.stderr)
        return 1
    return 0


__all__ = ["Barred", "CORE_SOCK", "DATA_DIR", "DB_FILE", "ETC_DIR", "FRESH", "NotUp", "Settings", "main", "serve", "settings"]
