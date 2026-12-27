"""restore.py — вход слияния восстанавливаемой копии вне процесса агента: `python -m awgbot agent restore`.

Зовёт сценарий восстановления (`awg-bot restore --yes`) от пользователя агента, когда агент и бот стоят:
`python -m awgbot agent restore --copy-fd N --plan-fd M` — приготовленная копия и план с одноразовым ключом
открытыми дескрипторами (их открывает сценарий в каталоге копий службы хоста; ключ второй раз на диск не
ложится). Из каталога копий агента вход не читает: служба хоста убирает оттуда подлинники, поставив юнит.
Окружение — юнита агента (`agent/main.py`). Живая база — только чтением; агент работает (его сокет принимает
соединение) — отказ `stop`: слияние судило бы по базе, которую агент пишет.

Порядок: копия ключом плана, правило приёма, копия′ и сверка плана (`backups.merging.open`); результат —
файловая копия основы (та же линия — живая база, другая — копия′) рядом с живой; роль сервера над ним — без
службы хоста (`HostClient.absent`: просьбы шагов к ней после коммита поставит сверка после старта), без
планировщика, сокета и шагов старта, каталог частей — только чтением (настройки
результата кладёт раскладка слияния); одной транзакцией — ключи состояния по реестру, шаги владельцев в
порядке слоёв, пересчёт подписок и учёта по всем профилям, закрытые адреса.

Выход: файлы агента — рядом с живыми под `.restore-new`; stdout — архив файлов службы хоста, итог слияния —
последним членом. Отказ (и обрыв записи stdout) — код 1, последняя строка stderr — JSON `{"code":
RestoreCode, "detail": …}`, файлов `.restore-new` нет; SIGTERM и SIGHUP — выход с той же уборкой. Код 2 —
окружение или аргументы заданы неверно.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import signal
import socket
import sys
import tempfile
from pathlib import Path
from typing import IO, Any, Final, Iterator, Mapping, Sequence, cast

from awgbot.agent import roles
from awgbot.agent.backups import _files, merging as bk
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.kernel import merging, migrate, schema
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Files, place, value_in
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import KERNEL, Queue
from awgbot.agent.kernel.host import HostClient
from awgbot.agent.kernel.wholedb import Ro, copy_file, open_ro
from awgbot.agent.kernel.errors import DbFileError
from awgbot.agent.kernel.wiring import Base
from awgbot.agent.main import DB_FILE, QUEUE_OWNER, Settings, settings
from awgbot.agent.peers import api as peers_api
from awgbot.agent.roles import server as server_role
from awgbot.agent.settings import model as settings_model
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import GW_INTERFACE
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.common import timeouts, version
from awgbot.proto import release

log = logging.getLogger("awgbot.agent.restore")

BATCH: Final = 1000                        # профилей за вызов пересчёта (`users.model.ProfileSet`)
PAGE: Final = 200
_SIDES: Final = ("-journal", "-wal", "-shm")
WORK: Final = ".restore-work-"             # временный каталог входа (копия′) в каталоге данных: убирается на входе


class _Idle:
    """Просьбы о тактах: планировщика у входа нет — такты пойдут у агента после старта."""

    def wake(self, name: str) -> None:
        pass

    def after(self, name: str, seconds: int, *, jitter: int = 0) -> None:
        pass

    def cancel(self, name: str) -> None:
        pass

    def monitor_s(self) -> int:              # такта у входа нет; период — по объявлению настройки
        return int(settings_model.MONITOR_MINUTES.default) * 60


def _unchanged(keys: tuple[str, ...]) -> None:     # настроек вход не меняет: пересчитывать расписания некому
    pass


def _remove(path: Path) -> None:
    for side in ("", *_SIDES):
        _files.remove(Path(str(path) + side))


def _outputs(conf: Settings) -> list[Path]:
    """Файлы агента, которые вход кладёт рядом с живыми (и вложенные): убираются перед работой и при отказе."""
    agent = conf.etc / "agent"
    extra = sorted(agent.rglob("*" + bk.SUFFIX)) if agent.is_dir() else []
    return [conf.data / (DB_FILE + bk.SUFFIX), conf.data / (bk.UI + bk.SUFFIX), *extra]


def _clean(conf: Settings) -> None:
    """Файлы результата и временные каталоги входа — прочь: оборванный прежний запуск их оставить мог."""
    for path in _outputs(conf):
        _remove(path)
    for left in conf.data.glob(WORK + "*"):
        shutil.rmtree(left, ignore_errors=True)


def _running(path: str) -> bool:
    """Агент работает: его сокет принимает соединение. Привета не ждём: вход идёт от пользователя агента, а ему
    слушатель класса не даёт и закрывает соединение без привета — по привету живой агент не отличить от
    остановленного. Сокета нет или на нём никто не слушает (файл остался от остановленного агента) — не работает.
    Иной отказ соединения (нет прав на путь, петля ссылок) — «не узнать», и это судится как «работает»: отказ `stop`
    повторяется, а слияние по базе, которую агент пишет, теряет его записи после снимка. Суждение — одним
    соединением: проверка пути заранее любой отказ чтения выдала бы за «сокета нет»."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeouts.LOCAL_CONNECT)
    try:
        sock.connect(path)
        return True
    except (FileNotFoundError, ConnectionRefusedError):
        return False
    except OSError as e:
        log.warning("сокет агента %s: соединение не прошло (%s) — агент считается работающим", path, e)
        return True
    finally:
        sock.close()


def _delete_journal(con: Any) -> None:
    """Журнал результата — `DELETE`: файл базы ставится на место один, без спутников; не встал — отказ."""
    got = con.execute("PRAGMA journal_mode = DELETE").fetchone()
    if got is None or str(got[0]).lower() != "delete":
        raise bk.Refused("merge", "journal_mode")


class _Undo(Exception):
    """Откат транзакции первой сверки настроек."""


def _settings_load(kernel: Kernel, assembled: roles.Assembled) -> None:
    """Первая сверка каталога настроек — шаг старта `settings.load`: до неё `Files` отдаёт умолчания, а
    пересчёт должен судить по действующим порогам и пределам живого каталога — не по умолчаниям и не по
    файлам копии. Замечание о непринятом сверка выпускает в транзакции вызывающего; транзакция
    откатывается: слияние событий не выпускает, о файлах скажет сверка агента на его старте."""
    step = next(s for s in assembled.of("settings").starts if s.name == "settings.load")
    with contextlib.suppress(_Undo), kernel.tx(immediate=True):
        step.run()
        raise _Undo


def assemble(conf: Settings, kernel: Kernel, clock: Clock) -> roles.Assembled:
    """Роль сервера над результатом: очередь событий — его, настройки — живого каталога частей, принятые
    первой сверкой."""
    found = roles.defs("server")
    files = Files(conf.etc, read_only=True)
    files.declare(settings_model.collect(tuple(d.model for d in found)))
    queue = Queue(kernel, clock=clock, owner=QUEUE_OWNER)
    base = Base("server", kernel, clock, queue.emitter_of(KERNEL), files, _Idle(), call_actor)
    site = roles.Site(queue=queue, files=files, setting_changed=_unchanged, data_dir=conf.data, conf_dir=conf.etc)
    assembled = server_role.server(base, HostClient.absent(), site)
    _settings_load(kernel, assembled)
    return assembled


def _recheck(assembled: roles.Assembled) -> list[str]:
    """Пересчёт подписок и учёта по всем профилям порциями, затем закрытые адреса — внутри транзакции слияния."""
    users = cast(users_api.Api, assembled.of("users").api)
    subs = cast(subscription_api.Api, assembled.of("subscription").api)
    traffic = cast(traffic_api.Api, assembled.of("traffic").api)
    ids: list[int] = []
    after = 0
    while True:
        page = users.list(order="created", after=after, limit=PAGE)
        ids += [int(p.id) for p in page.items]
        if page.next is None:
            break
        after = page.next
    for i in range(0, len(ids), BATCH):
        part: Any = ids[i:i + BATCH]
        subs.recheck(part)
        traffic.recheck(part)
    return [str(a) for a in cast(blocks_api.Api, assembled.of("blocks").api).closed()]


def provision_due(assembled: roles.Assembled, files: Mapping[str, bytes]) -> bool:
    """Обвязку доступа через шлюзы развернуть после замены: в результате линк обвязки задан, а на этом сервере
    его нет (новый сервер — линк пришёл из копии; так решал и прежний выпуск). Без этого агент поднялся бы с
    линком, которому не на чем стоять, и самопроверка обвязки не прошла бы. Живое — каталогом частей,
    результат — файлом раскладки (нет его в раскладке — остаётся живой)."""
    live = cast(slots_api.Api, assembled.of("slots").api).base_link()
    name = place(GW_INTERFACE)[0]
    got = value_in(files[name], GW_INTERFACE) if name in files else live
    return live is None and bool(str(got or "").strip())


def windows_of(assembled: roles.Assembled) -> list[str]:
    """Интерфейсы окна переезда результата — чтением договора `peers` над собранной базой: их конфиги из копии
    сценарий не называет человеку «положенными, но не поднятыми» (окном ведает переезд)."""
    return [str(i.name) for i in cast(peers_api.Ifaces, assembled.of("peers").api).ifaces() if i.role == "moving"]


@contextlib.contextmanager
def _second(opened: bk.Opened, live: Path) -> Iterator[tuple[Ro | None, Ro]]:
    """Вторая база (на той же линии — копия′, на другой — живая, не читается — нет) и копия′ — только чтением."""
    with open_ro(opened.copy_db) as copy:
        if opened.plan.same_line:
            yield copy, copy
            return
        try:
            other = open_ro(live) if opened.plan.line != "unreadable" else None
        except DbFileError as e:                       # план её прочёл, а слияние — нет: сливать не по чему
            raise bk.Refused("merge", type(e).__name__) from None
        try:
            yield other, copy
        finally:
            if other is not None:
                other.close()


def merge(conf: Settings, raw: bytes, plan: bytes, clock: Clock) -> bytes:
    """Слияние копии `raw` по файлу плана `plan`; ответ — архив выхода. Отказ — `bk.Refused`; файлов
    `.restore-new` тогда нет."""
    if conf.role != "server":
        raise bk.Refused("not_backup", "role")
    if _running(conf.sock):
        raise bk.Refused("stop", "agent")
    live = conf.data / DB_FILE
    tables = schema.collect(roles.defs("server"))
    statements: Sequence[str] = tuple(s for t in tables for s in t.statements)
    doc = bk.plan_doc(plan)
    result = conf.data / (DB_FILE + bk.SUFFIX)
    # копия′ — в каталоге данных, а не в общем `/tmp`: в ней расшифрованная база, а каталог данных — агента
    with tempfile.TemporaryDirectory(prefix=WORK, dir=conf.data) as tmp:
        opened = bk.open(raw, doc, folder=Path(tmp), live_db=live, installed=release.VERSION,
                         generation=lambda: int(version.supply(version.AWG_LOCK).generation), now=clock.now(),
                         schema=statements)
        try:
            copy_file(live if opened.plan.same_line else opened.copy_db, result)
        except (DbFileError, OSError) as e:
            raise bk.Refused("merge", type(e).__name__) from None
        kernel = Kernel(result)
        try:
            migrate.run(kernel, schema=statements)
            assembled = assemble(conf, kernel, clock)
            with _second(opened, live) as (other, copy):
                m = bk.context(opened, other, copy)
                with kernel.tx(immediate=True):
                    merging.run(kernel, assembled.modules, m)
                    blocked = _recheck(assembled)
            ui = bk.own_files(m)
            provision = provision_due(assembled, m.files)
            windows = windows_of(assembled)
            _delete_journal(kernel.conn())
        except bk.Refused:
            raise
        except Exception as e:                         # noqa: BLE001 — шаг или пересчёт не сложился: результата нет
            told = e.detail if isinstance(e, merging.MergeError) else ""
            if not told:                               # названную причину человеку скажет сценарий: это отказ, не сбой
                log.exception("слияние копии не сложилось")
            raise bk.Refused("merge", told or type(e).__name__) from None
        finally:
            kernel.close()
    for side in _SIDES:
        _files.remove(Path(str(result) + side))
    agent, out = bk.layout(m, bk.outcome(opened.plan, m, blocked, provision=provision, windows=windows))
    for name, data in agent.items():
        _files.write_private(conf.etc / (name + bk.SUFFIX), data)
    if ui is not None:
        _files.write_private(conf.data / (bk.UI + bk.SUFFIX), ui)
    return out


def run(conf: Settings, raw: bytes, plan: bytes, out: IO[bytes], err: IO[str], clock: Clock) -> int:
    """Вход целиком; ответ — код выхода. Отказ (и обрыв записи архива) — строка JSON последней в `err`, файлов
    `.restore-new` нет; выход по сигналу (`SystemExit`) убирает то же и выходит дальше."""
    _clean(conf)
    try:
        out.write(merge(conf, raw, plan, clock))
        out.flush()
    except BaseException as e:
        _clean(conf)
        if not isinstance(e, bk.Refused):
            if not isinstance(e, Exception):
                raise
            log.exception("слияние копии оборвалось")
            e = bk.Refused("merge", type(e).__name__)
        err.write(json.dumps({"code": e.code, "detail": e.detail}, ensure_ascii=False) + "\n")
        err.flush()
        return 1
    return 0


def _exit(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)                 # код выхода по сигналу — как у оболочки


def signals() -> None:
    """SIGTERM и SIGHUP (стоп юнита, обрыв терминала сценария) — `SystemExit`: уборка `run` и `finally` идёт."""
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _exit)


def fds(argv: Sequence[str]) -> tuple[int, int]:
    """Дескрипторы копии и плана из аргументов `--copy-fd N --plan-fd M` (в любом порядке); иначе — `ValueError`."""
    pairs = dict(zip(argv[::2], argv[1::2]))
    if len(argv) != 4 or set(pairs) != {"--copy-fd", "--plan-fd"} or not all(v.isdigit() for v in pairs.values()):
        raise ValueError("нужно: --copy-fd N --plan-fd M")
    return int(pairs["--copy-fd"]), int(pairs["--plan-fd"])


def _read(fd: int, limit: int | None = None) -> bytes:
    with os.fdopen(fd, "rb", closefd=True) as f:
        return f.read() if limit is None else f.read(limit + 1)


def main(argv: Sequence[str] | None = None) -> int:
    signals()
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    try:
        conf = settings(os.environ)
        copy_fd, plan_fd = fds(sys.argv[3:] if argv is None else argv)
        plan = _read(plan_fd, bk.PLAN_MAX)
        raw = _read(copy_fd)
    except (ValueError, OSError) as e:
        print(f"[awg-agent restore] {e}", file=sys.stderr)
        return 2
    return run(conf, raw, plan, sys.stdout.buffer, sys.stderr, Clock())


__all__ = ["BATCH", "WORK", "assemble", "fds", "main", "merge", "provision_due", "run", "signals",
           "windows_of"]
