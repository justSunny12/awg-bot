"""Общее для тестов модулей core: подставной хост `FakeHost`.

Модуль core получает хост объектом (`awgbot.core.os.host.Host`) и в тесте
проверяется по тому, какие команды он отдал и какие файлы записал. Подставной
хост ничего не запускает и пишет файлы в память, но проверяет команду и путь
теми же функциями, что настоящий (`program_of`, `absolute`), и отказывает теми
же отказами (`failed` с хвостом вывода, `limit`, `FileNotFoundError`): модуль,
который на настоящем хосте упал бы, падает и здесь.

Журнал `events` — общий для запусков, записей и удалений, в порядке вызовов:
тест утверждает «сначала записал конфиг, потом позвал программу» сравнением
списка. Чтения в журнал не попадают — они ничего на хосте не меняют.

    host = FakeHost(programs={"nft"})
    host.on(("nft", "-j", "list"), Done(0, '{"nftables": []}', ""))
    host.on(("nft", "-f"), ApiError("failed", {"cmd": "nft", "code": 1, "tail": "syntax"}))
    host.on(("nft",), lambda argv, stdin: Done(0, "", ""))
"""
from __future__ import annotations

import atexit
import errno
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Callable, Collection, Mapping, Sequence, Union

from awgbot.core import server
from awgbot.core.desired import Desired
from awgbot.core.os.host import READ_MAX, Done, LinuxHost, absolute, program_of, tail
from awgbot.core.os.programs import PROGRAMS
from awgbot.proto.errors import ApiError

Answer = Union[Done, BaseException, Callable[[tuple[str, ...], "bytes | None"], Done]]


@dataclass(frozen=True)
class Event:
    """Шаг журнала подставного хоста.

    `kind` — `run`, `write` или `remove`. У запуска — `argv`, `stdin`, `env`
    (ровно то, что назвал вызывающий, без системного `PATH` и локали) и
    `timeout`; у записи — `path`, `data`, `mode`; у удаления — `path`."""
    kind: str
    argv: tuple[str, ...] = ()
    stdin: bytes | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    timeout: float | None = None
    path: str = ""
    data: bytes | None = None
    mode: int | None = None


@dataclass
class File:
    data: bytes
    mode: int


class FakeHost:
    """Хост в памяти по протоколу `Host`."""

    def __init__(self, *, scripts: Sequence[str] = (), programs: Collection[str] = PROGRAMS) -> None:
        LinuxHost(scripts=scripts, programs=programs)          # те же требования к каталогам скриптов
        self._scripts = tuple(scripts)
        self._programs = frozenset(programs)
        self._rules: list[tuple[tuple[str, ...], Answer]] = []
        self.events: list[Event] = []
        self.files: dict[str, File] = {}

    # ── настройка ответов ────────────────────────────────────────────────────
    def on(self, prefix: Sequence[str], answer: Answer) -> None:
        """Ответ на команды, чей argv начинается с `prefix`. Из подходящих
        правил выбирается самое длинное начало, из равных — заданное позже.
        Ответ — `Done` (код не из `ok` даёт `failed`, как у настоящего),
        исключение (поднимается как есть) или функция `(argv, stdin) -> Done`."""
        self._rules.append((tuple(prefix), answer))

    def _answer(self, argv: tuple[str, ...]) -> Answer:
        best: tuple[int, Answer] | None = None
        for prefix, answer in self._rules:
            if argv[:len(prefix)] == prefix and (best is None or len(prefix) >= best[0]):
                best = (len(prefix), answer)
        return Done(0, "", "") if best is None else best[1]

    # ── что видно тесту ──────────────────────────────────────────────────────
    def commands(self) -> list[tuple[str, ...]]:
        """argv всех запусков по порядку."""
        return [e.argv for e in self.events if e.kind == "run"]

    def kinds(self) -> list[str]:
        return [e.kind for e in self.events]

    # ── протокол Host ────────────────────────────────────────────────────────
    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None,
            env: Mapping[str, str] | None = None, ok: Collection[int] = (0,)) -> Done:
        name = program_of(argv, self._programs, self._scripts)
        if not timeout > 0:
            raise ValueError("срок запуска — положительное число секунд")
        args = tuple(argv)
        self.events.append(Event("run", argv=args, stdin=stdin, env=dict(env or {}), timeout=timeout))
        answer = self._answer(args)
        if isinstance(answer, BaseException):
            raise answer
        done = answer if isinstance(answer, Done) else answer(args, stdin)
        if done.code not in ok:
            raise ApiError("failed", {"cmd": name, "code": done.code, "tail": tail(done.err or done.out)})
        return done

    def read(self, path: str, *, limit: int = READ_MAX) -> bytes:
        absolute(path)
        if path not in self.files:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
        data = self.files[path].data
        if len(data) > limit:
            raise ApiError("limit", {"why": "file", "max": limit})
        return data

    def write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        absolute(path)
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("данные файла — байты")
        self.events.append(Event("write", path=path, data=bytes(data), mode=mode))
        self.files[path] = File(bytes(data), mode)

    def remove(self, path: str) -> bool:
        absolute(path)
        self.events.append(Event("remove", path=path))
        return self.files.pop(path, None) is not None

    def exists(self, path: str) -> bool:
        absolute(path)
        return path in self.files



def core_over(host, root=None):
    """Собранный core над подставным хостом: принятое состояние — во временном
    каталоге (свой на вызов, убирается при выходе) или в названном `root`."""
    if root is None:
        root = tempfile.mkdtemp(prefix="awg-core-desired-")
        atexit.register(shutil.rmtree, root, True)
    from pathlib import Path
    desired = Desired(Path(root))
    desired.open()
    return server.build(host, desired)
