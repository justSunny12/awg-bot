"""Вход процесса роли стенда экранов: задание запуска, канал управления, обратный канал, журнал.

Процесс роли — дочерний Python того же дерева (контекст `forkserver`, сторона мира — `proc.py`). При входе, до
первой строки кода роли, он закрывает себе сеть (`tests5.kit.netguard`: подмена `socket` — на процесс, у процесса
тестов своя) и ставит выпуск и линию из задания (`Job.version`, `Job.line`) атрибутами `awgbot.proto.release` — тот
атрибут, который читают модули агента; дальше их никто не трогает, как у установки, где выпуск зашит в поставку.

Три канала:
- управление (мир → роль): `(операция, args, kw)` → `("ok", значение)` или `("err", Fault)`; исполнитель — главный
  поток процесса, вызовы идут по одному (мир шлёт их под замком). Канал закрыт без `down` (процесс тестов упал) —
  процесс кончается сам;
- обратный (роль → мир): порты, названные заданием (`Job.ports`), — `port(имя)(…)`; потоков у роли много, канал один,
  поэтому вызов — под замком;
- журнал: корневой обработчик процесса шлёт записи миру, тот переиздаёт их своим логгерам (их видит `caplog`).

Процесс с ролью (`Job.role`) поднимает её командой мира `up` (`proc_role.py`): провал подъёма — ответ этой команды,
а не смерть процесса; роль останавливается до ответа на `down`.

Исключение через границу — `Fault`: само, если переживает pickle туда и обратно тем же типом, и всегда тип, текст и
трасса той стороны, где оно случилось (`HostRefused` с позиционным `refusal` обратно не собирается — его везёт текст).
"""
from __future__ import annotations

import copy
import functools
import importlib
import logging
import pickle
import threading
import traceback
from dataclasses import dataclass
from multiprocessing.connection import Connection
from typing import Any, Callable

from awgbot.agent.kernel.wiring import Role
from awgbot.proto import release as own_release
from tests5.kit import netguard


@dataclass(frozen=True)
class Job:
    """Задание запуска: всё, что процесс роли знает о себе; прочее он спрашивает у мира обратными портами."""
    version: str                          # выпуск процесса — до сборки роли и на всю его жизнь
    line: str                             # линия выпуска
    name: str = ""                        # имя хоста роли — в провалах
    role: Role | None = None              # None — вход без роли
    tmp: str = ""                         # каталог роли: база, настройки
    sockdir: str = ""                     # каталог сокета агента (путь короче предела AF_UNIX)
    host_sock: str = ""                   # сокет службы хоста мира
    link_dir: str = ""                    # каталог сокетов линка
    clock_file: str = ""                  # файл «сейчас» часов мира
    zone: str = ""                        # пояс показа
    unmodeled: frozenset[str] = frozenset()   # шаги старта, которые модель хоста стенда не отвечает
    ports: tuple[str, ...] = ()           # обратные порты: вызов уходит в мир
    log_level: int = logging.WARNING      # уровень корня журнала процесса роли
    nets: tuple[str, ...] = ()            # модули, чей сетевой порт — у мира (обратный порт `net`)
    reopen: bool = False                  # база роли уже есть: перезапуск открывает её, а не создаёт


@dataclass(frozen=True)
class Fault:
    """Исключение одной стороны для другой: `exc` — само (или `None`, если pickle его не возит), `kind` — полное
    имя типа, `text`, `trace` — трасса там, где оно случилось."""
    exc: BaseException | None
    kind: str
    text: str
    trace: str


def fault(exc: BaseException) -> Fault:
    trace = "".join(traceback.format_exception(exc))
    try:
        same = type(pickle.loads(pickle.dumps(exc))) is type(exc)
    except Exception:  # noqa: BLE001 — любая неудача pickle значит одно: везём текстом
        same = False
    kind = f"{type(exc).__module__}.{type(exc).__qualname__}"
    return Fault(exc if same else None, kind, str(exc), trace)


def raised(found: Fault, side: str, fallback: Callable[[Fault], BaseException]) -> BaseException:
    """Исключение из `Fault` для этой стороны: само — с трассой той стороны заметкой (pickle трассу не возит),
    иначе — `fallback`."""
    if found.exc is None:
        return fallback(found)
    found.exc.add_note(f"трасса {side}:\n{found.trace}")
    return found.exc


class _Back:
    def __init__(self, conn: Connection) -> None:
        self._conn = conn
        self._lock = threading.Lock()

    def call(self, port: str, *args: Any, **kw: Any) -> Any:
        with self._lock:
            self._conn.send((port, args, kw))
            kind, value = self._conn.recv()
        if kind == "ok":
            return value
        raise raised(value, "мира", lambda f: RuntimeError(f"{f.kind}: {f.text}\n{f.trace}"))


class _Out(logging.Handler):
    """Корневой обработчик процесса роли: запись уходит в канал журнала сразу, под замком обработчика. Текст (с
    трассой исключения) собран здесь: аргументы и трасса записи pickle не обязаны переживать."""

    def __init__(self, conn: Connection) -> None:
        super().__init__()
        self._conn = conn

    def emit(self, record: logging.LogRecord) -> None:
        text = self.format(record)
        flat = copy.copy(record)
        flat.msg, flat.message, flat.args = text, text, None
        flat.exc_info, flat.exc_text, flat.stack_info = None, None, None
        try:
            self._conn.send(flat)
        except OSError:
            pass                     # мир уже закрыл канал: процесс доживает остановку, записи некому читать


_ports: dict[str, Callable[..., Any]] = {}


def port(name: str) -> Callable[..., Any]:
    """Обратный порт процесса роли по имени из задания."""
    assert name in _ports, f"порт {name!r} задание не называет: {sorted(_ports)}"
    return _ports[name]


def _run(ref: str, *args: Any, **kw: Any) -> Any:
    """`модуль:имя` — функция дерева, позванная в процессе роли."""
    module, _, attr = ref.partition(":")
    return getattr(importlib.import_module(module), attr)(*args, **kw)


def _version() -> tuple[str, str]:
    return own_release.VERSION, own_release.LINE


COMMANDS: dict[str, Callable[..., Any]] = {"version": _version, "run": _run}
DOWNS: list[Callable[[], None]] = []     # остановка того, что поднято в процессе (роль), — до ответа на `down`


def main(job: Job, control: Connection, back: Connection, log: Connection) -> None:
    netguard.install()
    setattr(own_release, "VERSION", job.version)
    setattr(own_release, "LINE", job.line)
    root = logging.getLogger()
    root.handlers[:] = [_Out(log)]
    root.setLevel(job.log_level)
    bridge = _Back(back)
    _ports.update({name: functools.partial(bridge.call, name) for name in job.ports})
    if job.role is not None:
        from . import proc_role         # роль поднимает команда мира `up`: её исход — ответ, а не смерть процесса
        COMMANDS.update(proc_role.commands(job))
    _serve(control)


def _serve(control: Connection) -> None:
    while True:
        try:
            op, args, kw = control.recv()
        except (EOFError, OSError):
            return
        if op == "down":
            try:
                for stop in DOWNS:
                    stop()
            except BaseException as exc:  # noqa: BLE001 — провал остановки роли — исход `down` для мира
                control.send(("err", fault(exc)))
                return
            control.send(("ok", netguard.take()))
            return
        try:
            reply: tuple[str, Any] = ("ok", COMMANDS[op](*args, **kw))
        except BaseException as exc:  # noqa: BLE001 — исход любой операции уходит миру, процесс живёт дальше
            reply = ("err", fault(exc))
        try:
            control.send(reply)
        except OSError:
            return
        except Exception as exc:  # noqa: BLE001 — ответ, который pickle не везёт, — отказ той же операции
            control.send(("err", fault(exc)))


__all__ = ["COMMANDS", "DOWNS", "Fault", "Job", "fault", "main", "port", "raised"]
