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

Здесь же `Kernel` — набор блокировок nft и цепочка FORWARD iptables в памяти
за подставным хостом, и `LocalCore` — core в том же процессе для прежнего
кода (`awgbot.infra.coreclient`); его ставит каждому тесту `tests/conftest.py`.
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



def hostless_core_argv(python: str) -> list[str]:
    """Команда запуска процесса core без программ хоста.

    Настоящий `python -m awgbot core` зовёт настоящие nft и iptables того
    хоста, где идёт набор: под root — тронул бы его ядро, без root — получил
    бы отказ, и исход теста зависел бы от машины. Здесь тот же вход пакета
    (`awgbot/__main__.py` через runpy, как у `-m`), но перечень каталогов
    программ у core пуст: любая программа — «нет на хосте»."""
    shim = ("import runpy, sys\n"
            "import awgbot.core.os.host as host\n"
            "host.PATH_ENV = '/nonexistent-awg-test-path'\n"
            "sys.argv = ['awgbot', 'core']\n"
            "runpy.run_module('awgbot', run_name='__main__', alter_sys=True)\n")
    return [python, "-c", shim]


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


# ── ядро хоста для блокировок ────────────────────────────────────────────────
NFT_LOAD = ("nft", "-f", "-")
NFT_LIST = ("nft", "-j", "list", "set", "inet", "awg_bot_drop", "blocked4")
IPT_LIST = ("iptables", "-w", "5", "-S", "FORWARD")
IPT_DEL = ("iptables", "-w", "5", "-D", "FORWARD")


def legacy_rule(addr):
    """Прежнее правило блокировки так, как его печатает `iptables -S`."""
    return f"-A FORWARD -s {addr}/32 -j DROP"


class Kernel:
    """Ядро хоста за подставным хостом: набор блокировок nft и цепочка FORWARD
    iptables. `nft -f -` ставит набор из строки `elements = { … }` текста,
    `nft -j list set` показывает его (таблицы нет — код 1, как у настоящего);
    `iptables -S FORWARD` печатает цепочку, `-D` снимает ровно совпавшее
    правило (нет такого — код 1).

    `legacy` — адреса прежних правил `-s адрес/32 -j DROP`, `forward` — строки
    цепочки как есть (чужие правила иной формы)."""

    def __init__(self, host=None, *, legacy=(), forward=(), blocked=None):
        self.forward = [*forward, *(legacy_rule(a) for a in legacy)]
        self.set = blocked                         # None — таблицы нет
        if host is not None:
            self.wire(host)

    def wire(self, host):
        host.on(NFT_LOAD, self.nft_load)
        host.on(("nft", "-j", "list", "set"), self.nft_list)
        host.on(IPT_LIST, self.ipt_list)
        host.on(IPT_DEL, self.ipt_del)
        return self

    def legacy(self):
        """Адреса прежних правил, что ещё стоят (с дублями, по порядку)."""
        import re
        return [m.group(1) for m in (re.fullmatch(r"-A FORWARD -s (\S+)/32 -j DROP", r) for r in self.forward) if m]

    def nft_load(self, argv, stdin):
        found = [ln.strip() for ln in stdin.decode("ascii").splitlines() if ln.strip().startswith("elements = {")]
        self.set = found[0][len("elements = {"):-1].strip().split(", ") if found else []
        return Done(0, "", "")

    def nft_list(self, argv, stdin):
        import json
        if self.set is None:
            return Done(1, "", "Error: No such file or directory")
        item = {"family": "inet", "name": "blocked4", "table": "awg_bot_drop", "type": "ipv4_addr"}
        if self.set:
            item["elem"] = list(self.set)
        return Done(0, json.dumps({"nftables": [{"metainfo": {"json_schema_version": 1}}, {"set": item}]}), "")

    def ipt_list(self, argv, stdin):
        return Done(0, "\n".join(["-P FORWARD ACCEPT", *self.forward]) + "\n", "")

    def ipt_del(self, argv, stdin):
        rule = "-A FORWARD " + " ".join(argv[5:])
        if rule in self.forward:
            self.forward.remove(rule)
            return Done(0, "", "")
        return Done(1, "", "iptables: Bad rule (does a matching rule exist in that chain?).")


class LocalCore:
    """Core в том же процессе для прежнего кода, который зовёт его через
    `awgbot.infra.coreclient` (`coreclient.use(LocalCore())`).

    Собирается при первом вызове — тест, который core не зовёт, ничего не
    платит. Над подставным хостом и ядром `kernel`; клиент класса `agent`,
    как у прежнего процесса на хосте. `calls` — имена вызванных операций."""

    def __init__(self, *, legacy=(), root=None):
        import threading
        self.host = FakeHost()
        self.kernel = Kernel(self.host, legacy=legacy)
        self.calls = []
        self._root = root
        self._built = None
        self._link = None
        self._lock = threading.Lock()

    @property
    def via(self):
        return "core"

    @property
    def core(self):
        """Собранный core (`restore`, `check`, `dispatcher`)."""
        self._ensure()
        return self._built

    def _ensure(self):
        from awgbot.proto.transport.inproc import InProc
        with self._lock:
            if self._link is None:
                self._built = core_over(self.host, self._root)
                link = InProc(self._built.dispatcher, client="agent", part="agent", via="core")
                link.hello()
                self._link = link
            return self._link

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        link = self._ensure()
        self.calls.append(method)
        return link.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)
