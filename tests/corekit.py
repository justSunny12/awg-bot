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
за подставным хостом, `RouteKernel` — таблица транзита nft и прежняя обвязка
транзита (ipset, mangle iptables), `GuardKernel` — таблица файервола хоста,
`DnsKernel` — таблица перехвата DNS и её
генератор, `LanmapKernel` — таблица адресов в туннеле, `HostFacts` — сборка
резолвера, юниты и пинг для самопроверки транзита, `AcctKernel` — таблица учёта РФ-трафика, `Awg` — интерфейсы AWG за ним (конфиги файлами хоста,
программы `awg` и `awg-quick`), `ZoneNet` — пространство гостевой зоны резерва (счётчики
интерфейсов внутри, снятие стороны линка), `LanHelpers` — помощники локальной сети шлюза (`awg-lan-*.sh`), `SshdHost` — sshd хоста (конфиги, `ss`, `sshd`, `systemctl`),
`installer_units` / `installer_runs` / `release_tgz` — команды установщика поставки и архив для него, и `LocalCore` — core в том же процессе для
прежнего кода (`awgbot.infra.coreclient`); его ставит каждому тесту
`tests/conftest.py`.
"""
from __future__ import annotations

import atexit
import errno
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
import io
from typing import IO, Callable, Collection, Mapping, Sequence, Union

from awgbot.core import server
from awgbot.core.desired import Desired
from awgbot.core.os.host import READ_MAX, Done, LinuxHost, absolute, copy_fd, program_of, regular_size, tail
from awgbot.core.os.programs import AWG_BOT, LAN_HELPERS, PROGRAMS
from awgbot.proto.errors import ApiError

Answer = Union[Done, BaseException, Callable[[tuple[str, ...], "bytes | None"], Done]]
_GUEST_IS_ACTIVE = ("systemctl", "is-active", "awg-bot-guest.service")   # как спрашивает служба хоста зоны
_GUEST_INACTIVE = Done(3, "inactive\n", "")


@dataclass(frozen=True)
class Event:
    """Шаг журнала подставного хоста.

    `kind` — `run`, `write`, `place`, `remove`, `mkdir`, `chmod`, `rmdir` или `rename`. У запуска —
    `argv`, `stdin`, `env` (ровно то, что назвал вызывающий, без системного `PATH` и
    локали) и `timeout`; у записи — `path`, `data`, `mode`; у закладки — ещё `owner`
    (`(uid, gid)` или `None`); у удаления — `path`; у каталога и смены прав — `path` и
    `mode`; у удаления каталога — `path`; у переименования — `path` и `to`."""
    kind: str
    argv: tuple[str, ...] = ()
    stdin: bytes | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    timeout: float | None = None
    path: str = ""
    data: bytes | None = None
    mode: int | None = None
    owner: tuple[int, int] | None = None
    to: str = ""


@dataclass
class File:
    data: bytes
    mode: int


class FakeHost:
    """Хост в памяти по протоколу `Host`."""

    def __init__(self, *, scripts: Sequence[str] = (), programs: Collection[str] = PROGRAMS,
                 helpers: Collection[str] = ()) -> None:
        LinuxHost(scripts=scripts, programs=programs, helpers=helpers)   # те же требования к каталогам скриптов и помощникам
        self._scripts = tuple(scripts)
        self._programs = frozenset(programs)
        self._helpers = frozenset(helpers)
        self._rules: list[tuple[tuple[str, ...], Answer]] = []
        self.events: list[Event] = []
        self.files: dict[str, File] = {}
        self.dirs: set[str] = set()
        self.dir_modes: dict[str, int] = {}                   # права каталогов, созданных или сменённых здесь
        self.links: dict[str, str] = {}
        self.owners: dict[str, int] = {}
        # каталог подставного хоста → каталог настоящего диска (или функция, называющая его в момент
        # чтения; `None` — не сейчас): файл, которого нет в памяти, читается оттуда — тест кладёт его
        # туда, где его прежде читал сам процесс; записи — в память, как всегда
        self.disk: dict[str, Union[str, Callable[[], "str | None"]]] = {}

    # ── настройка ответов ────────────────────────────────────────────────────
    def on(self, prefix: Sequence[str], answer: Answer) -> None:
        """Ответ на команды, чей argv начинается с `prefix`. Из подходящих
        правил выбирается самое длинное начало, из равных — заданное позже.
        Ответ — `Done` (код не из `ok` даёт `failed`, как у настоящего),
        исключение (поднимается как есть) или функция `(argv, stdin) -> Done`.
        Без подходящего правила — код 0 без вывода; только вопрос службы хоста о юните
        гостя (`systemctl is-active awg-bot-guest.service`) получает «inactive», код 3."""
        self._rules.append((tuple(prefix), answer))

    def _answer(self, argv: tuple[str, ...]) -> Answer:
        best: tuple[int, Answer] | None = None
        for prefix, answer in self._rules:
            if argv[:len(prefix)] == prefix and (best is None or len(prefix) >= best[0]):
                best = (len(prefix), answer)
        if best is None:
            # юнита гостя на чистом хосте нет — systemd отвечает «inactive» кодом 3: подъём зоны и новое
            # хранилище при неработающем госте идут, как на хосте; работающего гостя тест называет сам
            return _GUEST_INACTIVE if argv == _GUEST_IS_ACTIVE else Done(0, "", "")
        return best[1]

    # ── что видно тесту ──────────────────────────────────────────────────────
    def commands(self) -> list[tuple[str, ...]]:
        """argv всех запусков по порядку."""
        return [e.argv for e in self.events if e.kind == "run"]

    def kinds(self) -> list[str]:
        return [e.kind for e in self.events]

    # ── протокол Host ────────────────────────────────────────────────────────
    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None,
            env: Mapping[str, str] | None = None, ok: Collection[int] = (0,)) -> Done:
        name = program_of(argv, self._programs, self._scripts, self._helpers)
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

    def _real(self, path: str) -> str | None:
        """Путь на настоящем диске для файла каталога из `disk`; не из них — `None`."""
        for root, where in self.disk.items():
            base = root.rstrip("/")
            if path.startswith(base + "/"):
                real = where() if callable(where) else where
                if real:
                    return str(real).rstrip("/") + path[len(base):]
        return None

    def read(self, path: str, *, limit: int = READ_MAX) -> bytes:
        absolute(path)
        if path not in self.files:
            real = self._real(path)
            if real is None:
                raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
            with open(real, "rb") as src:                       # `open` в момент вызова: подмены тестов доходят
                got = src.read(limit + 1)
            data = got.encode() if isinstance(got, str) else got
            if len(data) > limit:
                raise ApiError("limit", {"why": "file", "max": limit})
            return data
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
        real = self._real(path)
        return path in self.files or (real is not None and os.path.lexists(real))

    def regular(self, path: str) -> bool:
        """Обычный файл — есть в `files` и не записан ссылкой в `links` (ссылку тест кладёт сам)."""
        absolute(path)
        if path in self.files:
            return path not in self.links
        real = self._real(path)
        return real is not None and os.path.isfile(real) and not os.path.islink(real)

    def names(self, path: str) -> tuple[str, ...]:
        absolute(path)
        prefix = path.rstrip("/") + "/"
        got = {p[len(prefix):].split("/", 1)[0] for p in self.files if p.startswith(prefix)}
        real = self._real(prefix + ".")
        if real is not None:
            try:
                got |= set(os.listdir(real[:-2] or "/"))
            except (FileNotFoundError, NotADirectoryError):
                pass
        return tuple(sorted(got))

    def mkdir(self, path: str, *, mode: int = 0o755) -> None:
        """Каталог — в `dirs` (повторно — ничего, но шаг журнала есть); на месте
        каталога файл — `FileExistsError`, как у настоящего."""
        absolute(path)
        if path in self.files:
            raise FileExistsError(errno.EEXIST, "File exists", path)
        self.events.append(Event("mkdir", path=path, mode=mode))
        if path not in self.dirs:
            self.dir_modes[path] = mode
        self.dirs.add(path)

    def chmod(self, path: str, mode: int) -> None:
        """Права файла (`files`) или каталога (`dirs`, права — в `dir_modes`); пути нет —
        `FileNotFoundError`, как у настоящего."""
        absolute(path)
        if path in self.files:
            self.files[path].mode = mode
        elif path in self.dirs:
            self.dir_modes[path] = mode
        else:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
        self.events.append(Event("chmod", path=path, mode=mode))

    def rmdir(self, path: str) -> bool:
        """Пустой каталог из `dirs` — прочь; в нём файл или каталог — `OSError` ENOTEMPTY;
        на месте каталога файл — `NotADirectoryError`; каталога нет — `False`."""
        absolute(path)
        self.events.append(Event("rmdir", path=path))
        if path in self.files:
            raise NotADirectoryError(errno.ENOTDIR, "Not a directory", path)
        if path not in self.dirs:
            return False
        inside = path.rstrip("/") + "/"
        if any(p.startswith(inside) for p in (*self.files, *self.dirs)):
            raise OSError(errno.ENOTEMPTY, "Directory not empty", path)
        self.dirs.discard(path)
        self.dir_modes.pop(path, None)
        return True

    def mode(self, path: str) -> int | None:
        absolute(path)
        return self.files[path].mode if path in self.files else None

    def link(self, path: str) -> str | None:
        """Ссылки — в `links` (путь → куда ведёт): тест кладёт их сам."""
        absolute(path)
        return self.links.get(path)

    def owner(self, path: str) -> int | None:
        """Владельцы — в `owners` (путь → uid): тест кладёт их сам."""
        absolute(path)
        return self.owners.get(path)

    def take(self, fd: int, path: str, *, limit: int, mode: int = 0o600) -> int:
        """Дескриптор читается настоящий (те же проверки вида и предела, что у
        настоящего хоста), файл ложится в память; шаг журнала — запись."""
        absolute(path)
        regular_size(fd, limit)
        if path in self.files:
            raise FileExistsError(errno.EEXIST, "File exists", path)
        buf = bytearray()
        copy_fd(fd, buf.extend, limit)
        self.events.append(Event("write", path=path, data=bytes(buf), mode=mode))
        self.files[path] = File(bytes(buf), mode)
        return len(buf)

    def open(self, path: str) -> IO[bytes]:
        absolute(path)
        if path not in self.files:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
        return io.BytesIO(self.files[path].data)

    def place(self, folder: str, name: str, source: bytes | int, *, mode: int, owner: tuple[int, int] | None,
              limit: int = READ_MAX) -> int:
        """Закладка: те же проверки имени, вида и предела источника, что у настоящего;
        ссылка на любом звене (`links`) — `OSError` ELOOP, как у настоящего; файл —
        в память, владелец — в `owners` (uid); шаг журнала — `place`."""
        absolute(folder)
        if not name or "/" in name or name in (".", ".."):
            raise ValueError(f"имя файла {name!r}: одно звено пути")
        path = f"{folder.rstrip('/')}/{name}"
        parts = folder.strip("/").split("/")
        if any("/" + "/".join(parts[:i]) in self.links for i in range(1, len(parts) + 1)):
            raise OSError(errno.ELOOP, "Too many levels of symbolic links", folder)
        if isinstance(source, (bytes, bytearray)):
            if len(source) > limit:
                raise ApiError("limit", {"why": "file", "max": limit})
            buf = bytes(source)
        else:
            regular_size(source, limit)
            got = bytearray()
            copy_fd(source, got.extend, limit)
            buf = bytes(got)
        self.events.append(Event("place", path=path, data=buf, mode=mode, owner=owner))
        self.links.pop(path, None)                              # ссылку на месте имени переименование заменяет
        self.files[path] = File(buf, mode)
        if owner is not None:
            self.owners[path] = owner[0]
        return len(buf)

    def rename(self, folder: str, name: str, to: str) -> bool:
        """Переименование в каталоге: те же проверки имён, что у настоящего; ссылка на звене пути
        к каталогу (`links`) — `OSError` ELOOP; ссылка на месте имени переезжает ссылкой (вместе с
        записью в `files`, если она есть), владелец — с ней; имени нет — `False`; шаг журнала —
        `rename` (`path` — откуда, `to` — куда)."""
        absolute(folder)
        for one in (name, to):
            if not one or "/" in one or one in (".", "..") or "\0" in one:
                raise ValueError(f"имя файла {one!r}: одно звено пути")
        parts = folder.strip("/").split("/")
        if any("/" + "/".join(parts[:i]) in self.links for i in range(1, len(parts) + 1)):
            raise OSError(errno.ELOOP, "Too many levels of symbolic links", folder)
        src, dst = f"{folder.rstrip('/')}/{name}", f"{folder.rstrip('/')}/{to}"
        if src not in self.files and src not in self.links:
            return False
        self.events.append(Event("rename", path=src, to=dst))
        for table in (self.files, self.links, self.owners):
            table.pop(dst, None)
            if src in table:
                table[dst] = table.pop(src)
        return True



# ── установщик поставки за подставным хостом ────────────────────────────────
@dataclass(frozen=True)
class InstallerUnit:
    """Команда установщика, ушедшая временным юнитом: имя юнита, окружение из
    `--setenv` и аргументы после пути `awg-bot`."""
    unit: str
    env: Mapping[str, str]
    args: tuple[str, ...]
    timeout: float | None = None


def installer_units(host) -> list[InstallerUnit]:
    """Временные юниты установщика (`systemd-run … awg-bot …`) по порядку запусков."""
    out = []
    for e in host.events:
        if e.kind != "run" or e.argv[:1] != ("systemd-run",) or AWG_BOT not in e.argv:
            continue
        at = e.argv.index(AWG_BOT)
        flags = e.argv[1:at]
        env = dict(f[len("--setenv="):].split("=", 1) for f in flags if f.startswith("--setenv="))
        unit = next((f[len("--unit="):] for f in flags if f.startswith("--unit=")), "")
        out.append(InstallerUnit(unit, env, tuple(e.argv[at + 1:]), e.timeout))
    return out


def installer_runs(host) -> list[list[str]]:
    """Все команды установщика, которые core отдал хосту (временным юнитом и
    обычным запуском): аргументы после пути `awg-bot` — `["__update_commit"]`,
    `["update", <файл>]`."""
    return [list(argv[argv.index(AWG_BOT) + 1:]) for argv in host.commands() if AWG_BOT in argv]


def release_tgz(version: str = "5.0.1", *, extra: bytes = b"") -> bytes:
    """Архив поставки с версией внутри (`awgbot/__version__.py`) — то, что core
    читает при установке; `extra` — чтобы получить другой архив той же версии."""
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, data in (("./awg-bot.sh", b"#!/bin/bash\n" + extra),
                           ("./awgbot/__version__.py", f'__version__ = "{version}"\n'.encode()),
                           ("./awgbot/__init__.py", b"")):
            info = tarfile.TarInfo(path)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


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


def core_over(host, root=None, *, awg_dir=None, scripts=None, update_keys=None):
    """Собранный core над подставным хостом: принятое состояние — во временном
    каталоге (свой на вызов, убирается при выходе) или в названном `root`;
    `awg_dir` — каталог конфигов AWG (не назван — умолчание core); `scripts` —
    каталог скриптов поставки (не назван — его нет, как у core без генераторов);
    `update_keys` — каталог ключей подписи выпусков (не назван — пустой каталог
    теста: ключей нет, как у поставки до их заведения, и что лежит в рабочей
    копии, на тест не влияет)."""
    if root is None:
        root = tempfile.mkdtemp(prefix="awg-core-desired-")
        atexit.register(shutil.rmtree, root, True)
    from pathlib import Path
    desired = Desired(Path(root))
    desired.open()
    kw = {"gw_lock": str(Path(root) / "awg-gw-apply.lock")}   # замок обвязки шлюза — в каталоге теста, не /run
    kw["update_keys"] = Path(update_keys) if update_keys is not None else Path(root) / "no-release-keys"
    if awg_dir is not None:
        kw["awg_dir"] = awg_dir
    if scripts is not None:
        kw["scripts"] = scripts
    return server.build(host, desired, **kw)


# ── ядро хоста для таблицы перехвата DNS ─────────────────────────────────────
SCRIPTS = "/opt/awg-bot/install/"                    # каталог скриптов поставки у юнита core
DNS_LIST = ("nft", "list", "table", "inet", "awg_bot_dns")
DNS_SCRIPT = (SCRIPTS + "routing-host-setup.sh", "--dns-table")
DNS_UNIT = "/etc/systemd/system/awg-bot-routing.service"   # юнит закреплённой обвязки маршрутизации


class DnsKernel:
    """Таблица перехвата DNS пользователей за подставным хостом.

    `nft list table inet awg_bot_dns` — код 0 и текст таблицы, если она стоит,
    иначе код 1, как у настоящего; генератор `routing-host-setup.sh --dns-table`
    ставит её. `fail` — ответ генератора вместо постановки: `Done` с ненулевым
    кодом (nft отверг) или исключение (`ApiError` хоста — скрипта нет, срок
    вышел); таблица тогда не появляется. `runs` — сколько раз звали генератор.
    Генератор с иными аргументами — ошибка теста: core зовёт его ровно так.

    `deployed` — закреплена ли обвязка маршрутизации на хосте: лежит ли файл
    её юнита `DNS_UNIT` среди файлов подставного хоста (`deploy()` кладёт,
    `undeploy()` убирает — так, как это делают развёртывание и откат скриптом,
    мимо журнала core). Из коробки обвязки нет: хост без неё — нейтральное
    состояние, а тест, которому она нужна, говорит это явно."""

    def __init__(self, host=None, *, present=False, deployed=False, scripts=SCRIPTS):
        self.present = present
        self.fail: Answer | None = None
        self.runs = 0
        self._script = scripts + "routing-host-setup.sh"
        self._host = None
        self._deployed = deployed
        if host is not None:
            self.wire(host)

    def wire(self, host):
        host.on(DNS_LIST, self.nft_list)
        host.on((self._script,), self.script)
        self._host = host
        if self._deployed:
            self.deploy()
        return self

    @property
    def deployed(self) -> bool:
        return self._host is not None and DNS_UNIT in self._host.files

    def deploy(self):
        """Обвязку развернули и закрепили: юнит лежит в каталоге systemd."""
        self._host.files[DNS_UNIT] = File(b"[Unit]\nDescription=awg-bot routing\n", 0o644)
        return self

    def undeploy(self):
        """Обвязку откатили (`routing-host-setup.sh --rollback`): юнита нет."""
        self._host.files.pop(DNS_UNIT, None)
        return self

    def reboot(self):
        """Перезагрузка (или таблицу сняли руками): в ядре её нет."""
        self.present = False

    def nft_list(self, argv, stdin):
        assert tuple(argv) == DNS_LIST, f"чтение таблицы, которого подставное ядро не знает: {argv!r}"
        if not self.present:
            return Done(1, "", "Error: No such file or directory\nlist table inet awg_bot_dns\n")
        return Done(0, "table inet awg_bot_dns {\n\tchain dns_intercept {\n\t}\n}\n", "")

    def script(self, argv, stdin):
        assert tuple(argv[1:]) == ("--dns-table",), f"генератор позван не так: {argv!r}"
        self.runs += 1
        if isinstance(self.fail, BaseException):
            raise self.fail
        if isinstance(self.fail, Done):
            return self.fail
        self.present = True
        return Done(0, "── Перехват DNS пользователей и отказ DoT (таблица nftables)\n", "")


# ── скрипты поставки, которые core зовёт по просьбе ──────────────────────────
ROUTE_HOST_SCRIPT = SCRIPTS + "routing-host-setup.sh"
ROUTE_LINK_SCRIPT = SCRIPTS + "routing-link-setup.sh"
ADMIN_DNS_SCRIPT = SCRIPTS + "awg-admin-dns-setup.sh"
USERS_DNS_SCRIPT = SCRIPTS + "awg-resolver-setup.sh"
PROVISION_STEPS = {("systemctl", "list-unit-files", "dnsmasq.service"): "unit",
                   ("apt-get", "install", "-y", "--no-install-recommends", "dnsmasq"): "apt",
                   (ROUTE_HOST_SCRIPT, "--apply"): "host", (ROUTE_HOST_SCRIPT, "--install-unit"): "pin",
                   (ROUTE_LINK_SCRIPT, "--apply"): "link"}


class SetupScripts:
    """Развёртывание обвязки маршрутизации и скрипты резолверов за подставным хостом.

    Развёртывание: пакет резолвера (`apt-get install … dnsmasq`) кладёт его юнит
    в `facts` (`HostFacts`), закрепление обвязки (`--install-unit`) кладёт юнит
    обвязки (`dns.deploy()`), прочие шаги отвечают кодом 0 и своим выводом
    (`out[шаг]`). `fail[шаг]` — ответ шага вместо этого: `Done` с ненулевым кодом,
    исключение (`ApiError` хоста — срок, нет программы) или функция `(argv, stdin)
    -> Done`; шаги — `apt`, `host`, `pin`, `link` (вопрос о юните — правилом
    `HostFacts`). `steps` — шаги развёртывания, дошедшие до хоста, по порядку.

    Резолверы: `admin` — вызовы скрипта резолвера администратора (адрес резолвера
    пользователей, окружение), `users` — скрипта резолвера пользователей (режим,
    адрес или пусто, окружение). Ответ — `admin_answer` / `users_answer` (`Done`,
    исключение, функция); до ответа зовётся `on_admin(upstream, env)` /
    `on_users(mode, addr)` — тест кладёт там файлы, по которым судит агент."""

    def __init__(self, host, *, dns=None, facts=None):
        self.host = host
        self._dns, self._facts = dns, facts
        self.fail: dict[str, Answer] = {}
        self.out = {"apt": "Setting up dnsmasq (2.90-4) ...\n", "host": "обвязка хоста: готово\n",
                    "pin": "юнит awg-bot-routing.service включён\n", "link": "link: awglink up\n"}
        self.admin: list[tuple[str, dict]] = []
        self.users: list[tuple[str, str, dict]] = []
        self.admin_answer: Answer = Done(0, "", "")
        self.users_answer: Answer = Done(0, "", "")
        self.on_admin = self.on_users = None
        for argv, step in PROVISION_STEPS.items():
            if step != "unit":
                host.on(argv, lambda a, s, step=step: self._step(step, a, s))
        host.on((ADMIN_DNS_SCRIPT,), self._admin)
        host.on((USERS_DNS_SCRIPT,), self._users)

    @property
    def steps(self) -> list[str]:
        return [PROVISION_STEPS[e.argv] for e in self.host.events if e.kind == "run" and e.argv in PROVISION_STEPS]

    @staticmethod
    def _give(answer, argv, stdin):
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, Done) else answer(argv, stdin)

    def _step(self, step, argv, stdin):
        if step in self.fail:
            return self._give(self.fail[step], argv, stdin)
        if step == "apt" and self._facts is not None:
            self._facts.units.add("dnsmasq.service")
        if step == "pin" and self._dns is not None:
            self._dns.deploy()
        return Done(0, self.out[step], "")

    def _admin(self, argv, stdin):
        assert argv[1] == "install" and len(argv) == 3, f"скрипт резолвера администратора позван не так: {argv!r}"
        env = dict(self.host.events[-1].env)
        self.admin.append((argv[2], env))
        if self.on_admin is not None:
            self.on_admin(argv[2], env)
        return self._give(self.admin_answer, argv, stdin)

    def _users(self, argv, stdin):
        assert len(argv) in (2, 3), f"скрипт резолвера пользователей позван не так: {argv!r}"
        mode, addr = argv[1], argv[2] if len(argv) == 3 else ""
        self.users.append((mode, addr, dict(self.host.events[-1].env)))
        if self.on_users is not None:
            self.on_users(mode, addr)
        return self._give(self.users_answer, argv, stdin)


# ── ядро хоста для таблицы файервола ─────────────────────────────────────────
GUARD = ("inet", "awg_bot_guard")
GUARD_CHECK = ("nft", "-c", "-f", "-")
GUARD_TABLE = ("nft", "-j", "list", "table", *GUARD)
GUARD_SET = ("nft", "-j", "list", "set", *GUARD)
GUARD_CHAIN = ("nft", "-j", "list", "chain", *GUARD)
GUARD_FILE = "/etc/nftables.d/awg-bot-guard.nft"
GUARD_ENABLE = ("systemctl", "enable", "nftables")


class GuardKernel:
    """Таблица файервола хоста `inet awg_bot_guard` за подставным хостом.

    Ядро держит ТЕКСТ последней принятой постановки (`text`; None — таблицы
    нет) и разбирает из него то, что core читает обратно: наборы (`set ИМЯ {` …
    `elements = { … }`), маскарад в цепочке postrouting, правила `dnat` цепочки
    prerouting. Команды:

    - `nft -c -f -` — проверка: `check_fail` (`Done` с ненулевым кодом или
      исключение) вместо согласия; текст не про эту таблицу — ошибка теста;
    - `nft -f -` и `nft -f <файл>` — постановка: `load_fail` вместо неё
      (таблица прежняя); из файла — читается файл подставного хоста;
    - `nft -j list table|set|chain inet awg_bot_guard …` — JSON той формы, что
      печатает настоящий; таблицы, набора или цепочки нет — код 1;
    - `systemctl enable nftables` — `enable_fail` вместо согласия.

    Руки снаружи: `edit(имя, элементы)` — набор поправили руками в ядре,
    `learn(имя, адрес, пакеты)` — динамический набор насчитал пакеты,
    `relay_packets` — счётчик пересылки, `reboot()` — таблицы в ядре нет.
    `loads` — тексты принятых постановок по порядку, с пометкой источника:
    ('stdin' | путь файла, текст)."""

    def __init__(self, host=None, *, stdin=True):
        self.text: str | None = None
        self.loads: list[tuple[str, str]] = []
        self.checks: list[str] = []
        self.check_fail: Answer | None = None
        self.load_fail: Answer | None = None
        self.enable_fail: Answer | None = None
        self.enables = 0
        self.edits: dict[str, list[str]] = {}          # набор → состав после правки руками
        self.learned: dict[str, dict[str, int]] = {}   # динамический набор → адрес → пакеты
        self.relay_packets = 0
        self._host = None
        if host is not None:
            self.wire(host, stdin=stdin)

    def wire(self, host, *, stdin=True):
        """`stdin=False` — `nft -f -` уже занят другим подставным ядром (у
        `LocalCore` текст про эту таблицу ему передаёт общий разборщик)."""
        host.on(GUARD_CHECK, self.nft_check)
        host.on(("nft", "-f"), self.nft_file)
        if stdin:
            host.on(NFT_LOAD, self.nft_stdin)
        host.on(GUARD_TABLE, self.nft_table)
        host.on(GUARD_SET, self.nft_set)
        host.on(GUARD_CHAIN, self.nft_chain)
        host.on(GUARD_ENABLE, self.enable)
        self._host = host
        return self

    # ── руки снаружи ─────────────────────────────────────────────────────────
    def reboot(self):
        """Таблицы в ядре нет (перезагрузка без загрузки файла, `nft delete table`)."""
        self.text, self.edits, self.learned = None, {}, {}

    def edit(self, name, elems):
        assert self.text is not None, "таблицы нет — править нечего"
        self.edits[name] = list(elems)

    def learn(self, name, addr, packets):
        self.learned.setdefault(name, {})[addr] = int(packets)

    # ── что видно тесту ──────────────────────────────────────────────────────
    def has_chain(self, name):
        """Цепочка в ядре: из тела таблицы или строкой `add chain` после него
        (так ставится метка пробной таблицы). Загрузка таблицы целиком (в её
        тексте `delete table`) сносит всё прежнее — текст ядра заменяется."""
        text = self.text or ""
        return f"    chain {name} {{" in text or f"add chain inet awg_bot_guard {name}" in text.splitlines()

    def members(self, name):
        """Состав набора в ядре; None — таблицы или набора нет."""
        if self.text is None:
            return None
        if name in self.edits:
            return list(self.edits[name])
        return _guard_elems(self.text, name)

    # ── nft ──────────────────────────────────────────────────────────────────
    @staticmethod
    def _ours(text):
        assert "table inet awg_bot_guard" in text, f"текст не про таблицу файервола хоста:\n{text[:200]}"

    @staticmethod
    def _fail(answer):
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def nft_check(self, argv, stdin):
        text = (stdin or b"").decode("utf-8")
        self._ours(text)
        self.checks.append(text)
        if self.check_fail is not None:
            return self._fail(self.check_fail)
        return Done(0, "", "")

    def _load(self, source, text):
        self._ours(text)
        if self.load_fail is not None:
            return self._fail(self.load_fail)
        self.text, self.edits = text, {}
        self.loads.append((source, text))
        return Done(0, "", "")

    def nft_stdin(self, argv, stdin):
        return self._load("stdin", (stdin or b"").decode("utf-8"))

    def nft_file(self, argv, stdin):
        assert len(argv) == 3 and argv[2] != "-", f"nft -f, которого подставное ядро не знает: {argv!r}"
        path = argv[2]
        if path not in self._host.files:
            return Done(1, "", f"Error: Could not process rule: No such file or directory\n{path}\n")
        return self._load(path, self._host.files[path].data.decode("utf-8"))

    def enable(self, argv, stdin):
        assert tuple(argv) == GUARD_ENABLE, argv
        self.enables += 1
        if self.enable_fail is not None:
            return self._fail(self.enable_fail)
        return Done(0, "", "Created symlink /etc/systemd/system/sysinit.target.wants/nftables.service\n")

    @staticmethod
    def _missing(what):
        return Done(1, "", f"Error: No such file or directory\nlist {what}\n")

    def _doc(self, items):
        import json
        return Done(0, json.dumps({"nftables": [{"metainfo": {"version": "1.1.1", "json_schema_version": 1}},
                                                *items]}), "")

    def _set_item(self, name):
        import ipaddress
        item = {"family": "inet", "name": name, "table": "awg_bot_guard", "type": "ipv4_addr"}
        elems: list = []
        for e in self.members(name) or []:
            net = ipaddress.ip_network(e, strict=False)
            if "/" in e and net.prefixlen != net.max_prefixlen:
                elems.append({"prefix": {"addr": str(net.network_address), "len": net.prefixlen}})
            else:
                elems.append(str(net.network_address))
        for addr, packets in self.learned.get(name, {}).items():
            elems.append({"elem": {"val": addr, "timeout": 600, "expires": 300,
                                   "counter": {"packets": packets, "bytes": packets * 60}}})
        if elems:
            item["elem"] = elems
        return {"set": item}

    def _rules(self):
        """Правила, которые core читает обратно: маскарад и пересылка (dnat)."""
        out = []
        chain = None
        for line in (self.text or "").splitlines():
            s = line.strip()
            if line.startswith("    chain "):
                chain = s.split()[1]
                continue
            if chain == "postrouting" and s.endswith("masquerade") and "@tunnel_nets4" in s:
                out.append({"rule": {"family": "inet", "table": "awg_bot_guard", "chain": chain,
                                     "expr": [{"match": {"op": "==", "left": {"payload": {"protocol": "ip",
                                                                                         "field": "saddr"}},
                                                         "right": "@tunnel_nets4"}},
                                              {"masquerade": None}]}})
            if chain == "prerouting" and " dnat ip to " in s:
                expr: list = [{"match": {"op": "==", "left": {"payload": {"protocol": "udp", "field": "dport"}},
                                         "right": 0}}]
                if " counter " in f" {s} ":
                    expr.append({"counter": {"packets": self.relay_packets, "bytes": self.relay_packets * 100}})
                expr.append({"dnat": {"family": "ip", "addr": s.rsplit(" ", 1)[-1]}})
                out.append({"rule": {"family": "inet", "table": "awg_bot_guard", "chain": chain, "expr": expr}})
        return out

    def nft_table(self, argv, stdin):
        assert tuple(argv) == GUARD_TABLE, argv
        if self.text is None:
            return self._missing("table inet awg_bot_guard")
        # Как настоящий `nft -j list table`: таблица, её цепочки (и метка пробы,
        # поставленная строкой `add chain`), наборы, правила
        chains = [{"chain": {"family": "inet", "table": "awg_bot_guard", "name": n}}
                  for n in _guard_chain_names(self.text)]
        sets = [self._set_item(n) for n in _guard_set_names(self.text)]
        return self._doc([{"table": {"family": "inet", "name": "awg_bot_guard", "handle": 9}},
                          *chains, *sets, *self._rules()])

    def nft_set(self, argv, stdin):
        assert len(argv) == len(GUARD_SET) + 1, argv
        name = argv[-1]
        if self.text is None or name not in _guard_set_names(self.text):
            return self._missing(f"set inet awg_bot_guard {name}")
        return self._doc([self._set_item(name)])

    def nft_chain(self, argv, stdin):
        assert len(argv) == len(GUARD_CHAIN) + 1, argv
        name = argv[-1]
        if self.text is None or not self.has_chain(name):
            return self._missing(f"chain inet awg_bot_guard {name}")
        return self._doc([{"chain": {"family": "inet", "table": "awg_bot_guard", "name": name}},
                          *(r for r in self._rules() if r["rule"]["chain"] == name)])


def _guard_set_names(text):
    import re
    return re.findall(r"(?m)^    set (\w+) \{$", text)


def _guard_chain_names(text):
    import re
    return re.findall(r"(?m)^    chain (\w+) \{$", text) + re.findall(r"(?m)^add chain inet awg_bot_guard (\w+)$", text)


def _guard_elems(text, name):
    """Элементы набора из текста таблицы (как их поставил бы `nft -f`)."""
    inside = False
    for line in text.splitlines():
        if line == f"    set {name} {{":
            inside = True
            continue
        if inside:
            if line == "    }":
                return []
            s = line.strip()
            if s.startswith("elements = {"):
                return [e.strip() for e in s[len("elements = {"):-1].split(",") if e.strip()]
    return None


# ── ядро хоста для блокировок ────────────────────────────────────────────────
NFT_LOAD = ("nft", "-f", "-")
NFT_LIST = ("nft", "-j", "list", "set", "inet", "awg_bot_drop", "blocked4")
IPT_LIST = ("iptables", "-w", "2", "-S", "FORWARD")
IPT_DEL = ("iptables", "-w", "2", "-D", "FORWARD")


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


# ── ядро хоста для таблицы транзита ──────────────────────────────────────────
ROUTE_LIST = ("nft", "-j", "list", "table", "inet", "awg_bot_route")
MANGLE = ("iptables", "-w", "2", "-t", "mangle")
_RT = "inet awg_bot_route"
LEGACY_CLAMP = "-p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu"


class RouteError(Exception):
    """Строка операции, которую настоящий nft отверг бы: вся операция откатывается."""


class RouteKernel:
    """Ядро хоста за подставным хостом: таблица транзита `inet awg_bot_route`
    и прежняя обвязка транзита (наборы ipset, цепочки mangle iptables).

    `nft -f -` исполняет текст операции атомарно, как настоящий: все строки
    или ни одной; отвергнутая строка — код 1 и прежнее состояние. Понимает
    ровно те формы, что собирает `core/route/table.py`; строка иной формы —
    ошибка теста (`AssertionError`), а не молчание: модуль, заговоривший на
    новом языке, обязан сначала научить ему этот подставной класс. Как у
    настоящего: повторное `add table|set|chain` и повторная вставка стоящего
    элемента — не ошибка; правило на набор, которого нет, `flush` и
    `add element` в отсутствующий набор, `delete set` набора, которого нет
    или на который ссылается правило, — ошибка всей операции.

    `nft -j list table inet awg_bot_route` отвечает JSON той же формы, что
    настоящий (объекты `set`, `chain`, `rule` с выражениями `match`); таблицы
    нет — код 1. Текст операций, не про таблицу транзита, уходит `other`
    (у `LocalCore` — набору блокировок), без `other` — ошибка теста.

    Прежняя обвязка: `ipsets` — имя → члены как их печатает `ipset save`
    (адреса и подсети), `prerouting` и `mangle_forward` — строки цепочек
    mangle как в `iptables -S`, `rt_chain` — правила цепочки `AWGBOT_RT`
    (`None` — цепочки нет). Набор, на который ссылается правило `AWGBOT_RT`
    (`--match-set`), `ipset destroy` не снимает (код 1), цепочку с правилами
    или с переходом в неё `-X` не снимает — как настоящие; `ipset list -n`
    печатает имена наборов."""

    def __init__(self, host=None, *, other=None, ipsets=None, prerouting=(), mangle_forward=(), rt_chain=None):
        self.table = False
        self.sets: dict[str, list[str]] = {}
        self.chains: dict[str, dict] = {}            # имя → {"hook": str | None, "rules": [правило]}
        self.loads: list[str] = []                   # тексты принятых операций по порядку
        self.other = other
        self.ipsets: dict[str, list[str]] = {k: list(v) for k, v in (ipsets or {}).items()}
        self.prerouting = list(prerouting)
        self.mangle_forward = list(mangle_forward)
        self.rt_chain = None if rt_chain is None else list(rt_chain)
        self.ip_rules: list[dict] = []               # политика: правила как у `ip -j rule`
        self.ip_routes: dict[int, list[dict]] = {}   # таблица → маршруты как у `ip -j route`
        self.links: set[str] = set(self.LINKS)       # линки, которые есть: маршрут в иной ядро не примет
        self.subnet_routes: dict[str, list[dict]] = {}   # подсеть → её маршруты в main, как у `ip -j route show <подсеть>`
        self.addrs: dict[str, list[str]] = {}        # интерфейс → адреса IPv4 с префиксом, как у `ip -j -4 addr show dev`
        self._pref = 32000
        if host is not None:
            self.wire(host)

    def wire(self, host):
        host.on(NFT_LOAD, self.nft_load)
        host.on(ROUTE_LIST, self.nft_list)
        host.on(("ipset", "list", "-n"), self.ipset_list)
        host.on(("ipset", "save"), self.ipset_save)
        host.on(("ipset", "destroy"), self.ipset_destroy)
        host.on(MANGLE, self.iptables)
        host.on(("ip",), self.ip)
        return self

    # ── политика маршрутизации: `ip rule`, `ip route` ────────────────────────
    # Правила — словари, как их печатает `ip -j rule` (`priority`, `src`, `fwmark`,
    # `iif`, `table` строкой); маршруты — по таблицам, словари как у `ip -j route`.
    # Линки — `links`: маршрут в отсутствующий линк ядро не принимает. Факты
    # самопроверки и зондов: `ip link show <линк>` (линк из `links` или `addrs`),
    # `ip -j route show <подсеть>` без таблицы — маршруты подсети из
    # `subnet_routes`, `ip -j -4 addr show dev <линк>` — адреса из `addrs`.
    LINKS = ("awggw1", "awggw2", "awgpair", "awglink")

    def ip(self, argv, stdin):
        a = list(argv[1:])
        if a and a[0] == "-j":
            a = a[1:]
        if a in (["-V"], ["--version"]):
            return Done(0, "ip utility, iproute2-6.1.0, libbpf 1.1.0\n", "")
        if a[:2] == ["rule", "show"]:
            return Done(0, json.dumps(self.ip_rules), "")
        if a[:2] == ["rule", "add"]:
            r = self._ip_rule(a[2:])
            if "priority" not in r:
                self._pref -= 1
                r["priority"] = self._pref
            r.setdefault("src", "all")
            self.ip_rules.append(r)
            return Done(0, "", "")
        if a[:2] == ["rule", "del"]:
            r = self._ip_rule(a[2:])
            for have in self.ip_rules:
                if all(str(have.get(k)) == str(v) for k, v in r.items()):
                    self.ip_rules.remove(have)
                    return Done(0, "", "")
            return Done(2, "", "RTNETLINK answers: No such file or directory")
        if a[:2] == ["route", "show"] and "table" not in a:
            # маршрут подсети в main: явных нет — пустой список, как у настоящего
            return Done(0, json.dumps(self.subnet_routes.get(a[2], [])), "")
        if a[:2] == ["link", "show"]:
            dev = a[2]
            if dev not in self.links and dev not in self.addrs:
                return Done(1, "", f'Device "{dev}" does not exist.')
            return Done(0, f"7: {dev}: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420 qdisc noqueue state UNKNOWN\n", "")
        if a[:4] == ["-4", "addr", "show", "dev"]:
            dev = a[4]
            if dev not in self.links and dev not in self.addrs:
                return Done(1, "", f'Device "{dev}" does not exist.')
            info = [{"family": "inet", "local": c.split("/")[0], "prefixlen": int(c.split("/")[1]), "scope": "global"}
                    for c in self.addrs.get(dev, [])]
            return Done(0, json.dumps([{"ifindex": 7, "ifname": dev, "addr_info": info}]), "")
        if a[:2] == ["route", "show"]:
            t = int(a[a.index("table") + 1])
            if t not in self.ip_routes:                   # таблицы, куда ничего не клали, для ядра нет
                return Done(2, "", "Error: ipv4: FIB table does not exist.\nDump terminated\n")
            return Done(0, json.dumps(self.ip_routes[t]), "")
        if a[:2] == ["route", "replace"]:
            dev = a[a.index("dev") + 1]
            if dev not in self.links:
                return Done(1, "", f'Cannot find device "{dev}"')
            t = int(a[a.index("table") + 1])
            r = {"dst": "default", "dev": dev, "flags": []}
            if "via" in a:
                r["gateway"] = a[a.index("via") + 1]
            self.ip_routes[t] = [x for x in self.ip_routes.get(t, []) if x["dst"] != "default"] + [r]
            return Done(0, "", "")
        if a[:2] == ["route", "flush"]:
            self.ip_routes.pop(int(a[a.index("table") + 1]), None)
            return Done(0, "", "")
        return Done(255, "", f"ip: подставное ядро не знает команды {' '.join(a)}")

    @staticmethod
    def _ip_rule(a):
        """Разбор аргументов `ip rule add/del` в словарь как у `ip -j rule`: метка и
        маска — отдельными полями `fwmark`/`fwmask` (так печатает iproute2 6.x; маска
        не названа — поля `fwmask` нет)."""
        keys = {"lookup": "table", "from": "src", "iif": "iif"}
        r: dict = {}
        for k, v in zip(a[::2], a[1::2]):
            if k == "pref":
                r["priority"] = int(v)
            elif k == "fwmark":
                mark, _, mask = v.partition("/")
                r["fwmark"] = mark
                if mask:
                    r["fwmask"] = mask
            else:
                r[keys[k]] = v
        return r

    def rule_lines(self):
        """Правила в ядре коротко: («0x1/0x1» или входной линк, таблица)."""
        return [((r["fwmark"] + "/" + r["fwmask"]) if "fwmask" in r else r.get("fwmark") or r.get("iif"), r["table"])
                for r in self.ip_rules]

    def route_dev(self, table):
        """Линк маршрута по умолчанию таблицы; нет — None."""
        return next((r["dev"] for r in self.ip_routes.get(table, []) if r["dst"] == "default"), None)

    # ── руки снаружи: резолвер, администратор, перезагрузка ──────────────────
    def learn(self, name, *addrs):
        """Резолвер положил адреса в набор назначений (`--nftset` dnsmasq)."""
        import ipaddress
        assert self.table and name in self.sets, f"набора {name} нет — резолверу некуда класть"
        for a in addrs:
            ipaddress.IPv4Address(a)
            if a not in self.sets[name]:
                self.sets[name].append(a)

    def reboot(self):
        """Перезагрузка хоста: таблицы транзита в ядре нет."""
        self.table, self.sets, self.chains = False, {}, {}

    def members(self, name):
        """Состав набора, отсортированный по значению адреса."""
        import ipaddress
        return sorted(self.sets[name], key=ipaddress.IPv4Address)

    def rules(self, chain):
        return list(self.chains[chain]["rules"]) if chain in self.chains else []

    # ── nft ──────────────────────────────────────────────────────────────────
    def nft_load(self, argv, stdin):
        text = (stdin or b"").decode("ascii")
        if "awg_bot_route" not in text:
            assert self.other is not None, f"операция не про таблицу транзита:\n{text}"
            return self.other(argv, stdin)
        import copy
        saved = copy.deepcopy((self.table, self.sets, self.chains))
        for n, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                self._line(line)
            except RouteError as e:
                self.table, self.sets, self.chains = saved
                return Done(1, "", f"/dev/stdin:{n}:1-{len(line)}: Error: {e}\n{line}\n")
        self.loads.append(text)
        return Done(0, "", "")

    def _line(self, line):
        import ipaddress
        import re
        name = r"([A-Za-z][A-Za-z0-9_]*)"
        if line == f"add table {_RT}":
            self.table = True
            return
        if not self.table:
            raise RouteError("Could not process rule: No such file or directory")
        if m := re.fullmatch(rf"add set {_RT} {name} \{{ type ipv4_addr; \}}", line):
            self.sets.setdefault(m.group(1), [])
            return
        if m := re.fullmatch(rf"flush set {_RT} {name}", line):
            self._set(m.group(1)).clear()
            return
        if m := re.fullmatch(rf"add element {_RT} {name} \{{ (.+) \}}", line):
            members = self._set(m.group(1))
            for a in m.group(2).split(", "):
                try:
                    ipaddress.IPv4Address(a)
                except ValueError:
                    raise RouteError(f"syntax error, unexpected {a!r}") from None
                if a not in members:
                    members.append(a)
            return
        if m := re.fullmatch(rf"delete set {_RT} {name}", line):
            self._set(m.group(1))
            if any(m.group(1) in rule[1:3] for c in self.chains.values() for rule in c["rules"] if rule[0] == "mark"):
                raise RouteError("Could not process rule: Device or resource busy")
            del self.sets[m.group(1)]
            return
        if m := re.fullmatch(rf"add chain {_RT} {name}(?: \{{ type filter hook (\w+) priority mangle; "
                             r"policy accept; \})?", line):
            held = self.chains.setdefault(m.group(1), {"hook": m.group(2), "rules": []})
            if held["hook"] != m.group(2):
                raise RouteError("Could not process rule: Operation not supported")
            return
        if m := re.fullmatch(rf"flush chain {_RT} {name}", line):
            self._chain(m.group(1))["rules"].clear()
            return
        if m := re.fullmatch(rf"add rule {_RT} {name} (.+)", line):
            self._chain(m.group(1))["rules"].append(self._rule(m.group(2)))
            return
        raise AssertionError(f"строка операции, которой подставное ядро не знает: {line!r}")

    def _set(self, name):
        if name not in self.sets:
            raise RouteError(f"Could not process rule: No such file or directory (set {name})")
        return self.sets[name]

    def _chain(self, name):
        if name not in self.chains:
            raise RouteError(f"Could not process rule: No such file or directory (chain {name})")
        return self.chains[name]

    def _rule(self, text):
        import ipaddress
        import re
        if m := re.fullmatch(r"ip saddr @(\w+) ip daddr @(\w+) meta mark set meta mark or 0x([0-9a-f]+)", text):
            self._set(m.group(1))
            self._set(m.group(2))
            return ("mark", m.group(1), m.group(2), int(m.group(3), 16))
        if m := re.fullmatch(r"ip saddr (\S+) jump (\w+)", text):
            self._chain(m.group(2))
            return ("hook", str(ipaddress.IPv4Network(m.group(1))), m.group(2))
        if m := re.fullmatch(r'oifname "([^"]+)" tcp flags syn / syn,rst tcp option maxseg size set rt mtu', text):
            return ("clamp", m.group(1))
        raise AssertionError(f"правило, которого подставное ядро не знает: {text!r}")

    def nft_list(self, argv, stdin):
        import ipaddress
        import json
        if not self.table:
            return Done(1, "", "Error: No such file or directory\nlist table inet awg_bot_route\n"
                               "           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n")
        base = {"family": "inet", "table": "awg_bot_route"}
        out: list[dict] = [{"metainfo": {"version": "1.0.9", "release_name": "Old Doc Yak #3",
                                         "json_schema_version": 1}},
                           {"table": {"family": "inet", "name": "awg_bot_route", "handle": 7}}]
        handle = 1
        for name, members in self.sets.items():
            item = {**base, "name": name, "type": "ipv4_addr", "handle": handle}
            if members:
                item["elem"] = sorted(members, key=ipaddress.IPv4Address)
            out.append({"set": item})
            handle += 1
        for name, chain in self.chains.items():
            item = {**base, "name": name, "handle": handle}
            if chain["hook"]:
                item.update(type="filter", hook=chain["hook"], prio=-150, policy="accept")
            out.append({"chain": item})
            handle += 1
        for name, chain in self.chains.items():
            for rule in chain["rules"]:
                out.append({"rule": {**base, "chain": name, "handle": handle, "expr": _route_expr(rule)}})
                handle += 1
        return Done(0, json.dumps({"nftables": out}), "")

    # ── прежняя обвязка ──────────────────────────────────────────────────────
    def ipset_list(self, argv, stdin):
        """`ipset list -n`: имена наборов по строке, в порядке создания."""
        assert tuple(argv) == ("ipset", "list", "-n"), f"ipset list, которого подставное ядро не знает: {argv!r}"
        return Done(0, "".join(f"{name}\n" for name in self.ipsets), "")

    def ipset_save(self, argv, stdin):
        name = argv[2]
        if name not in self.ipsets:
            return Done(1, "", "ipset v7.19: The set with the given name does not exist\n")
        kind = "hash:net" if name.startswith("vpn_") else "hash:ip"
        lines = [f"create {name} {kind} family inet hashsize 1024 maxelem 65536 bucketsize 12 initval 0x5c1e1d3b",
                 *(f"add {name} {m}" for m in self.ipsets[name])]
        return Done(0, "\n".join(lines) + "\n", "")

    def ipset_destroy(self, argv, stdin):
        name = argv[2]
        if name not in self.ipsets:
            return Done(1, "", "ipset v7.19: The set with the given name does not exist\n")
        if any(f"--match-set {name} " in rule for rule in self.rt_chain or ()):
            return Done(1, "", "ipset v7.19: Set cannot be destroyed: it is in use by a kernel component\n")
        del self.ipsets[name]
        return Done(0, "", "")

    def iptables(self, argv, stdin):
        args = list(argv[5:])
        missing = Done(1, "", "iptables: No chain/target/match by that name.\n")
        if args == ["-S", "PREROUTING"]:
            return Done(0, "\n".join(["-P PREROUTING ACCEPT", *self.prerouting]) + "\n", "")
        if args[:2] == ["-D", "PREROUTING"] or args[:2] == ["-D", "FORWARD"]:
            chain = self.prerouting if args[1] == "PREROUTING" else self.mangle_forward
            rule = "-A " + " ".join(args[1:])
            if rule in chain:
                chain.remove(rule)
                return Done(0, "", "")
            return Done(1, "", "iptables: Bad rule (does a matching rule exist in that chain?).\n")
        if args == ["-F", "AWGBOT_RT"]:
            if self.rt_chain is None:
                return missing
            self.rt_chain.clear()
            return Done(0, "", "")
        if args == ["-X", "AWGBOT_RT"]:
            if self.rt_chain is None:
                return missing
            if self.rt_chain or any("-j AWGBOT_RT" in r for r in self.prerouting):
                return Done(1, "", "iptables v1.8.11 (nf_tables): CHAIN_DEL failed (Device or resource busy)\n")
            self.rt_chain = None
            return Done(0, "", "")
        raise AssertionError(f"команда iptables, которой подставное ядро не знает: {argv!r}")


def _route_expr(rule):
    """Выражения правила в JSON так, как их печатает настоящий nft."""
    import ipaddress

    def payload(field, proto="ip"):
        return {"payload": {"protocol": proto, "field": field}}
    if rule[0] == "mark":
        return [{"match": {"op": "==", "left": payload("saddr"), "right": f"@{rule[1]}"}},
                {"match": {"op": "==", "left": payload("daddr"), "right": f"@{rule[2]}"}},
                {"mangle": {"key": {"meta": {"key": "mark"}}, "value": {"|": [{"meta": {"key": "mark"}}, rule[3]]}}}]
    if rule[0] == "hook":
        net = ipaddress.IPv4Network(rule[1])
        right = (str(net.network_address) if net.prefixlen == 32
                 else {"prefix": {"addr": str(net.network_address), "len": net.prefixlen}})
        return [{"match": {"op": "==", "left": payload("saddr"), "right": right}}, {"jump": {"target": rule[2]}}]
    return [{"match": {"op": "==", "left": {"meta": {"key": "oifname"}}, "right": rule[1]}},
            {"match": {"op": "==", "left": {"&": [payload("flags", "tcp"), {"|": ["syn", "rst"]}]}, "right": "syn"}},
            {"mangle": {"key": {"tcp option": {"name": "maxseg", "field": "size"}}, "value": {"rt": {"key": "mtu"}}}}]


# ── таблица адресов в туннеле inet awg_lan_map ───────────────────────────────
LANMAP_LIST = ("nft", "list", "tables")
LANMAP_CHECK = ("nft", "-c", "-f", "-")
LANMAP_DROP = ("nft", "delete", "table", "inet", "awg_lan_map")
LANMAP_HEAD = "table inet awg_lan_map\ndelete table inet awg_lan_map\ntable inet awg_lan_map {"


class LanmapKernel:
    """Таблица адресов в туннеле `inet awg_lan_map` за подставным хостом.

    `text` — текст стоящей таблицы (то, что принял `nft -f -`), None — её нет;
    `others` — прочие таблицы ядра, как их печатает `nft list tables`.
    `nft -c -f -` и `nft -f -` принимают только текст этой таблицы (атомарная
    замена `table; delete table; table {…}`), иное — ошибка теста;
    `check_fail`/`load_fail` — ответ вместо принятия (`Done` с ненулевым кодом
    или исключение хоста). `nft delete table inet awg_lan_map` без таблицы —
    код 1, как у настоящего. `reboot()` — таблицы нет (файла загрузки у неё
    нет, перезагрузку она не переживает). Подключается последней: `nft -f -` и
    `nft -c -f -` у хоста она забирает себе."""

    def __init__(self, host=None, *, others=("table inet awg_bot_guard",)):
        self.text: str | None = None
        self.others = list(others)
        self.checks: list[str] = []
        self.loads: list[str] = []
        self.check_fail: Answer | None = None
        self.load_fail: Answer | None = None
        if host is not None:
            self.wire(host)

    def wire(self, host):
        host.on(LANMAP_LIST, self.nft_tables)
        host.on(LANMAP_CHECK, self.nft_check)
        host.on(NFT_LOAD, self.nft_load)
        host.on(("nft", "delete", "table"), self.nft_drop)
        return self

    def reboot(self):
        self.text = None

    @staticmethod
    def _ours(stdin):
        text = (stdin or b"").decode("utf-8")
        assert LANMAP_HEAD in text, f"текст не про таблицу адресов в туннеле:\n{text[:200]}"
        return text

    @staticmethod
    def _answer(answer, argv, stdin):
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, Done) else answer(argv, stdin)

    def nft_tables(self, argv, stdin):
        lines = [*self.others, *(["table inet awg_lan_map"] if self.text is not None else [])]
        return Done(0, "".join(ln + "\n" for ln in lines), "")

    def nft_check(self, argv, stdin):
        self.checks.append(self._ours(stdin))
        if self.check_fail is not None:
            return self._answer(self.check_fail, argv, stdin)
        return Done(0, "", "")

    def nft_load(self, argv, stdin):
        text = self._ours(stdin)
        if self.load_fail is not None:
            return self._answer(self.load_fail, argv, stdin)
        self.text = text
        self.loads.append(text)
        return Done(0, "", "")

    def nft_drop(self, argv, stdin):
        assert tuple(argv) == LANMAP_DROP, f"снятие чужой таблицы: {argv!r}"
        if self.text is None:
            return Done(1, "", "Error: No such file or directory; did you mean table 'awg_bot_guard' in family inet?\n"
                               "delete table inet awg_lan_map\n                  ^^^^^^^^^^^\n")
        self.text = None
        return Done(0, "", "")


# ── ядро хоста для таблицы учёта РФ-трафика ──────────────────────────────────
ACCT_LIST = ("nft", "-j", "list", "table", "inet", "awg_bot_acct")
ACCT_CHECK = ("nft", "-c", "-f", "-")
_ACCT = "inet awg_bot_acct"


class AcctKernel:
    """Таблица учёта РФ-трафика `inet awg_bot_acct` за подставным хостом.

    Исполняет текст постановки построчно, как настоящий nft — одной
    транзакцией: строка не прошла (счётчика нет, элемент карты занят, счётчик
    ещё в карте) — код 1, таблица прежняя. `nft -c -f -` — тот же разбор без
    постановки. `nft -j list table` печатает счётчики, карты и правила той
    формы, что настоящий; таблицы нет — код 1 со словами nft.

    `present` — таблица стоит; `counters` — имя → байты; `maps` — карта →
    адрес → счётчик; `sets` — набор → элементы; `rules` — тексты правил
    цепочки; `handle` — handle таблицы (новая таблица — новый).
    `checks`/`loads` — тексты по порядку (`loads` — только принятые);
    `check_fail`/`load_fail`/`list_fail` — ответ вместо исполнения (`Done` или
    исключение хоста). Руки снаружи: `count(имя, байты)` — счётчик насчитал,
    `reboot()` — таблицы нет."""

    def __init__(self, host=None):
        self.present = False
        self.handle = 0
        self.counters: dict[str, int] = {}
        self.maps: dict[str, dict[str, str]] = {}
        self.sets: dict[str, list[str]] = {}
        self.rules: list[str] = []
        self.checks: list[str] = []
        self.loads: list[str] = []
        self.check_fail: Answer | None = None
        self.load_fail: Answer | None = None
        self.list_fail: Answer | None = None
        if host is not None:
            self.wire(host)

    def wire(self, host):
        host.on(ACCT_LIST, self.nft_list)
        host.on(ACCT_CHECK, self.nft_check)
        host.on(NFT_LOAD, self.nft_load)
        return self

    # ── руки снаружи ─────────────────────────────────────────────────────────
    def count(self, name, add):
        assert name in self.counters, f"счётчика {name} в таблице нет: {sorted(self.counters)}"
        self.counters[name] += add

    def reboot(self):
        self._set((False, self.handle, {}, {}, {}, []))

    # ── nft ──────────────────────────────────────────────────────────────────
    @staticmethod
    def ours(stdin):
        return _ACCT.encode() in (stdin or b"")

    @staticmethod
    def _answer(answer, argv, stdin):
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, Done) else answer(argv, stdin)

    def _state(self):
        import copy
        return copy.deepcopy((self.present, self.handle, self.counters, self.maps, self.sets, self.rules))

    def _set(self, state):
        self.present, self.handle, self.counters, self.maps, self.sets, self.rules = state

    def _run(self, text):
        """Исполнить текст; отказ строки — `Done` с кодом 1 и состояние как было."""
        saved = self._state()
        for n, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            why = self._line(line)
            if why:
                self._set(saved)
                return Done(1, "", f"/dev/stdin:{n}:1-{len(line)}: Error: {why}\n{line}\n")
        return Done(0, "", "")

    def _line(self, line):
        import re
        m = re.fullmatch(rf"(add|flush|delete) (table|set|map|counter|chain|element|rule) {_ACCT}(?: (.*))?", line)
        assert m, f"строка, которой подставное ядро учёта не знает: {line!r}"
        verb, what, rest = m.group(1), m.group(2), m.group(3) or ""
        if what == "table":
            assert verb == "add", line
            if not self.present:
                self.present, self.handle = True, self.handle + 1
            return ""
        if not self.present:
            return "No such file or directory"
        name = rest.split(" ", 1)[0]
        if (verb, what) == ("add", "set"):
            self.sets.setdefault(name, [])
        elif (verb, what) == ("flush", "set"):
            self.sets[name] = []
        elif (verb, what) == ("add", "map"):
            self.maps.setdefault(name, {})
        elif (verb, what) == ("add", "counter"):
            self.counters.setdefault(name, 0)            # `add` существующего — не ошибка и показаний не трогает
        elif (verb, what) == ("delete", "counter"):
            if name not in self.counters:
                return "No such file or directory"
            if any(name in held.values() for held in self.maps.values()):
                return "Device or resource busy"
            del self.counters[name]
        elif (verb, what) == ("add", "chain"):
            pass
        elif (verb, what) == ("flush", "chain"):
            self.rules = []
        elif (verb, what) == ("add", "rule"):
            self.rules.append(rest)
        elif what == "element" and verb in ("add", "delete"):
            body = rest[rest.index("{") + 1:rest.rindex("}")].strip()
            if name in self.sets:
                assert verb == "add", line
                self.sets[name] += [e.strip() for e in body.split(",")]
            elif verb == "add":
                addr, _, counter = (x.strip().strip('"') for x in body.partition(":"))
                if addr in self.maps[name]:
                    return "File exists"
                if counter not in self.counters:
                    return "No such file or directory"
                self.maps[name][addr] = counter
            else:
                if body not in self.maps[name]:
                    return "No such file or directory"
                del self.maps[name][body]
        else:
            raise AssertionError(f"строка, которой подставное ядро учёта не знает: {line!r}")
        return ""

    def nft_check(self, argv, stdin):
        text = (stdin or b"").decode("ascii")
        self.checks.append(text)
        if self.check_fail is not None:
            return self._answer(self.check_fail, argv, stdin)
        saved = self._state()
        done = self._run(text)
        self._set(saved)
        return done

    def nft_load(self, argv, stdin):
        text = (stdin or b"").decode("ascii")
        if self.load_fail is not None:
            return self._answer(self.load_fail, argv, stdin)
        done = self._run(text)
        if done.code == 0:
            self.loads.append(text)
        return done

    def nft_list(self, argv, stdin):
        import json
        if self.list_fail is not None:
            return self._answer(self.list_fail, argv, stdin)
        if not self.present:
            return Done(1, "", "Error: No such file or directory\nlist table inet awg_bot_acct\n"
                               "                ^^^^^^^^^^^^\n")
        base = {"family": "inet", "table": "awg_bot_acct"}
        out: list[dict] = [{"metainfo": {"version": "1.0.9", "release_name": "Old Doc Yak #3", "json_schema_version": 1}},
                           {"table": {"family": "inet", "name": "awg_bot_acct", "handle": self.handle}}]
        for name, value in self.counters.items():
            out.append({"counter": {**base, "name": name, "handle": 1, "packets": value // 1000, "bytes": value}})
        for name, elems in self.maps.items():
            item = {**base, "name": name, "type": "ipv4_addr", "handle": 2, "map": "counter"}
            if elems:
                item["elem"] = [[addr, counter] for addr, counter in elems.items()]
            out.append({"map": item})
        out.append({"chain": {**base, "name": "forward", "handle": 3, "type": "filter", "hook": "forward", "prio": 10,
                              "policy": "accept"}})
        for n, _rule in enumerate(self.rules):
            out.append({"rule": {**base, "chain": "forward", "handle": 10 + n, "expr": []}})
        return Done(0, json.dumps({"nftables": out}), "")


def legacy_hook(net):
    """Прежний переход в маркировку так, как его печатает `iptables -S`."""
    return f"-A PREROUTING -s {net} -j AWGBOT_RT"


def legacy_clamp(link):
    """Прежняя подрезка MSS на линке так, как её печатает `iptables -S`."""
    return f"-A FORWARD -o {link} {LEGACY_CLAMP}"


# ── факты хоста для самопроверки транзита и пинга ────────────────────────────
# `dnsmasq --version` сборки с наборами nftables (так её печатает Debian 13)
DNSMASQ_NFTSET = ("Dnsmasq version 2.90  Copyright (c) 2000-2024 Simon Kelley\n"
                  "Compile time options: IPv6 GNU-getopt DBus no-UBus i18n IDN2 DHCP DHCPv6 no-Lua TFTP "
                  "conntrack ipset nftset auth cryptohash DNSSEC loop-detect inotify dumpfile\n")


class HostFacts:
    """Ответы хоста на вопросы самопроверки транзита и пинга, которые не про
    таблицы: сборка резолвера, юниты служб, ICMP до адреса.

    `dnsmasq` — что печатает `dnsmasq --version` (None — программы нет:
    `unavailable`, как у настоящего хоста); `units` — юниты, которые знает
    `systemctl list-unit-files` (строка вывода, как у настоящего: имя и
    состояние); `rtt` — адрес → времена ответов в мс по порядку запросов
    (адреса нет — все запросы потеряны: код 1 и ни одной строки `time=`).

    Железо и модуль ядра — как у хоста без них: `module` — (version, srcversion)
    из `modinfo amneziawg` (None — модуля нет: код 1); `smart` — код возврата
    `smartctl -H` (None — программы нет); `throttled` — что печатает `vcgencmd
    get_throttled` (None — программы нет)."""

    def __init__(self, host=None, *, dnsmasq: str | None = DNSMASQ_NFTSET, units=("dnsmasq.service",)):
        self.dnsmasq = dnsmasq
        self.units: set[str] = set(units)
        self.rtt: dict[str, list[float]] = {}
        self.module: tuple[str, str] | None = None
        self.smart: int | None = None
        self.throttled: str | None = None
        if host is not None:
            self.wire(host)

    def wire(self, host):
        host.on(("dnsmasq", "--version"), self._version)
        host.on(("systemctl", "list-unit-files"), self._units)
        host.on(("ping",), self._ping)
        host.on(("modinfo", "amneziawg"), self._modinfo)
        host.on(("smartctl", "-H"), self._smartctl)
        host.on(("vcgencmd", "get_throttled"), self._vcgencmd)
        return self

    def _modinfo(self, argv, stdin):
        if self.module is None:
            return Done(1, "", "modinfo: ERROR: Module amneziawg not found.\n")
        version, src = self.module
        return Done(0, "filename:       /lib/modules/6.12.0/updates/dkms/amneziawg.ko.xz\n"
                       "license:        GPL v2\n"
                    + (f"version:        {version}\n" if version else "")
                    + (f"srcversion:     {src}\n" if src else "")
                    + "depends:        udp_tunnel,ip6_udp_tunnel\nvermagic:       6.12.0 SMP preempt mod_unload aarch64\n", "")

    def _smartctl(self, argv, stdin):
        if self.smart is None:
            raise ApiError("unavailable", {"cmd": "smartctl"})
        return Done(self.smart, "SMART overall-health self-assessment test result: PASSED\n", "")

    def _vcgencmd(self, argv, stdin):
        if self.throttled is None:
            raise ApiError("unavailable", {"cmd": "vcgencmd"})
        return Done(0, self.throttled, "")

    def _version(self, argv, stdin):
        if self.dnsmasq is None:
            raise ApiError("unavailable", {"cmd": "dnsmasq"})
        return Done(0, self.dnsmasq, "")

    def _units(self, argv, stdin):
        asked = [a for a in argv[2:] if not a.startswith("-")]
        rows = [f"{u} enabled enabled" for u in sorted(self.units) if not asked or u in asked]
        return Done(0, "UNIT FILE STATE PRESET\n" + "".join(r + "\n" for r in rows)
                    + f"\n{len(rows)} unit files listed.\n", "")

    def _ping(self, argv, stdin):
        addr = argv[-1]
        times = self.rtt.get(addr, [])
        lines = [f"64 bytes from {addr}: icmp_seq={i + 1} ttl=64 time={t} ms\n" for i, t in enumerate(times)]
        return Done(0 if times else 1, f"PING {addr} ({addr}) 56(84) bytes of data.\n" + "".join(lines), "")


# ── интерфейсы AWG за подставным хостом ──────────────────────────────────────
# директивы awg-quick в [Interface]: `awg-quick strip` их убирает, `awg syncconf` их не знает
QUICK_KEYS = ("Address", "DNS", "MTU", "Table", "PreUp", "PostUp", "PreDown", "PostDown", "SaveConfig")


class Awg:
    """Интерфейсы AWG за подставным хостом: конфиги — файлами хоста
    (`<каталог>/<имя>.conf`), ядро — пиры каждого интерфейса в памяти.

    Программы ведут себя как настоящие в том, что важно core:
    - `awg pubkey` выводит открытый ключ из закрытого на вводе (не ключ — код 1);
    - `awg-quick strip <путь>` печатает конфиг без директив awg-quick (комментарии
      и прочие строки — как есть; файла нет — код 1);
    - `awg syncconf <имя> /dev/stdin` ставит в ядро пиров конфига с ввода; директива
      awg-quick на вводе — код 1 «Line unrecognized», как у настоящего;
    - `awg show <имя> dump` печатает строку интерфейса и пиров ядра (у пира из
      `live` — полная строка с рукопожатием и счётчиками, иначе краткая);
    - `awg-quick down/up <путь>` снимают и поднимают интерфейс из файла;
    - `awg set <имя> peer <ключ> allowed-ips <a,b>` ставит пиру разрешённые адреса в
      ядре, не в конфиге (пустая строка — снять все; пира не было — заводится, как у
      настоящего); `awg set <имя> peer <ключ> endpoint <адрес>` — адрес второй стороны
      пира в ядре (`live`, рукопожатие и счётчики прежние); интерфейса нет — код 1.
    `synced` — что ушло в `syncconf` (имя, ввод), по порядку.

        awg = Awg(host, awg_dir="/etc/amnezia/amneziawg")
        awg.put("awg0", CONF)
    """

    def __init__(self, host, *, awg_dir=None):
        from awgbot.core.iface.ops import AWG_DIR
        self.host = host
        self.dir = (awg_dir or AWG_DIR).rstrip("/")
        self.kernel: dict[str, dict[str, list[str]]] = {}
        self.live: dict[str, tuple[str, int, int, int]] = {}      # ключ → (откуда, рукопожатие, принято, отправлено)
        self.synced: list[tuple[str, bytes]] = []
        host.on(("awg", "pubkey"), self._pubkey)
        host.on(("awg-quick", "strip"), self._strip)
        host.on(("awg", "syncconf"), self._syncconf)
        host.on(("awg", "show"), self._show)
        host.on(("awg", "set"), self._set)
        host.on(("awg-quick", "down"), self._down)
        host.on(("awg-quick", "up"), self._up)

    # ── настройка и что видно тесту ──────────────────────────────────────────
    def path(self, iface="awg0"):
        return f"{self.dir}/{iface}.conf"

    def put(self, iface, text, *, up=True):
        """Конфиг интерфейса — файлом хоста (без журнала: это состояние до теста);
        `up` — интерфейс поднят, и пиры конфига уже в ядре."""
        self.host.files[self.path(iface)] = File(text.encode("utf-8"), 0o600)
        if up:
            self.kernel[iface] = _peers(text)
        return self

    def text(self, iface="awg0"):
        return self.host.files[self.path(iface)].data.decode("utf-8")

    def peers(self, iface="awg0"):
        """Пиры конфига: открытый ключ → разрешённые адреса."""
        return _peers(self.text(iface))

    def bind(self, monkeypatch):
        """Прежний код, который сам читает и пишет конфиг (`awg.read_file`,
        `awg.write_file`), — к тем же файлам, что правит core: один диск на двоих."""
        from awgbot.infra import awg as pkg

        def read_file(path):
            try:
                return self.host.read(path).decode("utf-8")
            except FileNotFoundError:
                raise pkg.AwgError(f"cat: {path}: No such file or directory") from None

        def write_file(path, content):
            mode = self.host.files[path].mode if path in self.host.files else 0o600
            self.host.write(path, content.encode("utf-8"), mode=mode)

        monkeypatch.setattr(pkg, "read_file", read_file)
        monkeypatch.setattr(pkg, "read_local", read_file)        # чтение без программы (копия, пакет резерва) — тот же диск
        monkeypatch.setattr(pkg, "write_file", write_file)
        return self

    # ── программы ────────────────────────────────────────────────────────────
    def _pubkey(self, argv, stdin):
        from awgbot.util import wgkeys
        try:
            return Done(0, wgkeys.pubkey_of((stdin or b"").decode().strip()) + "\n", "")
        except (ValueError, UnicodeDecodeError):
            return Done(1, "", "Key is not the correct length or format")

    def _strip(self, argv, stdin):
        path = argv[2]
        if path not in self.host.files:
            return Done(1, "", f"awg-quick: `{path}' does not exist")
        return Done(0, _stripped(self.host.files[path].data.decode("utf-8")),
                    f"Warning: `{path}' is world accessible\n" if self.host.files[path].mode & 0o077 else "")

    def _syncconf(self, argv, stdin):
        text = (stdin or b"").decode("utf-8")
        for line in text.splitlines():
            key = line.split("#", 1)[0].split("=", 1)[0].strip()
            if key in QUICK_KEYS:
                return Done(1, "", f"Line unrecognized: `{line.strip()}'\nConfiguration parsing error\n")
        self.synced.append((argv[2], stdin or b""))
        self.kernel[argv[2]] = _peers(text)
        return Done(0, "", "")

    def _show(self, argv, stdin):
        iface = argv[2]
        if iface not in self.kernel:
            return Done(1, "", "Unable to access interface: No such device")
        lines = ["\t".join(["(hidden)", "(hidden)", "51820", "off"])]
        for pub, allowed in self.kernel[iface].items():
            nets = ",".join(allowed) or "(none)"
            if pub in self.live:
                where, hs, rx, tx = self.live[pub]
                lines.append("\t".join([pub, "(none)", where, nets, str(hs), str(rx), str(tx), "off"]))
            else:
                lines.append("\t".join([pub, "(none)", "(none)", nets, "off"]))
        return Done(0, "\n".join(lines) + "\n", "")

    def _set(self, argv, stdin):
        assert len(argv) == 7 and argv[3] == "peer" and argv[5] in ("allowed-ips", "endpoint"), \
            f"подставное ядро не знает такой формы awg set: {argv}"
        iface, pub, value = argv[2], argv[4], argv[6]
        if iface not in self.kernel:
            return Done(1, "", "Unable to modify interface: No such device")
        if argv[5] == "endpoint":
            # адрес второй стороны — только в ядре; пира не было — заводится, как у настоящего
            self.kernel[iface].setdefault(pub, [])
            _, hs, rx, tx = self.live.get(pub, ("", 0, 0, 0))
            self.live[pub] = (value, hs, rx, tx)
            return Done(0, "", "")
        self.kernel[iface][pub] = [n for n in value.split(",") if n]
        return Done(0, "", "")

    def _iface_of(self, path):
        return path.rsplit("/", 1)[-1].removesuffix(".conf")

    def _down(self, argv, stdin):
        iface = self._iface_of(argv[2])
        if self.kernel.pop(iface, None) is None:
            return Done(1, "", f"awg-quick: `{iface}' is not a WireGuard interface")
        return Done(0, "", f"[#] ip link delete dev {iface}\n")

    def _up(self, argv, stdin):
        iface = self._iface_of(argv[2])
        if iface in self.kernel:
            return Done(1, "", f"awg-quick: `{iface}' already exists")
        if argv[2] not in self.host.files:
            return Done(1, "", f"awg-quick: `{argv[2]}' does not exist")
        self.kernel[iface] = _peers(self.host.files[argv[2]].data.decode("utf-8"))
        return Done(0, "", f"[#] ip link add {iface} type amneziawg\n")


def _peers(text):
    """Пиры текста конфига: открытый ключ → разрешённые адреса (как в файле)."""
    from awgbot.util import awgconf
    out: dict[str, list[str]] = {}
    for p in awgconf.split_conf(text)[1]:
        allowed = [ln.split("=", 1)[1] for ln in p["lines"] if ln.strip().startswith("AllowedIPs")]
        if p["pubkey"]:
            out[p["pubkey"]] = [v.strip() for a in allowed for v in a.split(",") if v.strip()]
    return out


def _stripped(text):
    out, inside = [], False
    for line in text.splitlines():
        key = line.split("#", 1)[0].split("=", 1)[0].strip()
        if key.startswith("["):
            inside = key == "[Interface]"
        if inside and key in QUICK_KEYS:
            continue
        out.append(line)
    return "\n".join(out) + "\n"


# ── ключи по форме для сервисов поверх fake_awg ──────────────────────────────
class LanHelpers:
    """Помощники локальной сети шлюза (`awg-lan-*.sh`) за подставным хостом.

    Из коробки их на диске core нет — как на шлюзе до первого прогона обвязки:
    `put()` кладёт все три (или названные), `drop()` убирает. Запуск отвечает
    кодом 0 и пустым выводом, пока тест не назвал своё (`host.on`). `real(путь,
    скрипт)` — запуск уходит настоящему скрипту (файл теста): входные файлы,
    которые core положил подставному хосту, выкладываются на диск рядом, а в
    аргументах их пути подменяются; окружение — процесса теста и названное core.
    `runs` — шаги журнала хоста с запусками помощников."""

    def __init__(self, host, *, present=False):
        self.host = host
        self._real = {}
        self._dir = None
        if present:
            self.put()

    def put(self, *paths):
        for path in paths or LAN_HELPERS:
            self.host.files[path] = File(b"#!/bin/sh\n", 0o755)

    def drop(self, *paths):
        for path in paths or LAN_HELPERS:
            self.host.files.pop(path, None)

    @property
    def runs(self):
        return [e for e in self.host.events if e.kind == "run" and e.argv[0] in LAN_HELPERS]

    def real(self, path, script):
        """Помощник `path` — настоящий скрипт `script` (и «на диске» core он есть)."""
        self._real[path] = str(script)
        self.put(path)
        self.host.on((path,), self._run)

    def _run(self, argv, stdin):
        import os
        import subprocess
        event = self.host.events[-1]                 # шаг этого запуска: окружение и срок, названные core
        if self._dir is None:
            self._dir = tempfile.mkdtemp(prefix="awg-lan-helpers-")
            atexit.register(shutil.rmtree, self._dir, True)
        args = [self._real[argv[0]]]
        for arg in argv[1:]:
            if arg in self.host.files:               # входной файл, который положил core
                real = os.path.join(self._dir, os.path.basename(arg))
                with open(real, "wb") as out:
                    out.write(self.host.files[arg].data)
                arg = real
            args.append(arg)
        try:
            proc = subprocess.run(args, capture_output=True, timeout=min(float(event.timeout or 60), 60.0),
                                  env={**os.environ, **event.env})
        except subprocess.TimeoutExpired:
            raise ApiError("failed", {"cmd": os.path.basename(argv[0]), "why": "timeout", "tail": ""}) from None
        return Done(proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace"))


SSHD_MAIN = "/etc/ssh/sshd_config"
SSHD_DROPINS = "/etc/ssh/sshd_config.d"
SSHD_SOCKET_DROPIN = "/etc/systemd/system/ssh.socket.d/awg-bot.conf"
SSHD_PID = 612


class SshdHost:
    """sshd за подставным хостом: конфиги — файлами хоста, программы `ss`,
    `sshd`, `systemctl`, `omv-confdbadm` — ответами.

    Модель — как у настоящего: `sshd -T` называет порты из строк `Port` всех
    файлов конфига в порядке подключения (ни одной — 22), `effective` — назвать
    своё; `sshd -t` отказывает при `check_ok=False`. Слушает демон то, что
    прочитал при последнем перезапуске: `systemctl restart <служба>` ставит
    `listening` по конфигу, `restart ssh.socket` (при `socket=True` слушает
    systemd) — по `ListenStream` drop-in'а сокета; `silent=True` — после
    перезапуска никто не слушает; `fail_restart` — столько ближайших
    перезапусков отказывают. `busy` — порт → имя чужого процесса на нём
    (пустое имя — сокет без имени). `omv` — ключ базы OMV → документ (None —
    программы нет). Сокеты sshd держит процесс `SSHD_PID` (бинарь sshd, uid 0).
    Отдельный ответ тест перекрывает своим `host.on` с тем же началом."""

    def __init__(self, host, *, main="Include /etc/ssh/sshd_config.d/*.conf\nPort 22\n", socket=False,
                 check_ok=True, effective=None, silent=False, units=("ssh.service",), omv=None):
        self.host = host
        self.socket, self.check_ok, self.effective, self.silent = socket, check_ok, effective, silent
        self.units, self.omv = set(units), omv
        self.busy: dict[int, str] = {}
        self.fail_restart = 0
        self.extra = ""                              # чужие строки вывода `ss -Hltnp`
        if main is not None:
            host.files[SSHD_MAIN] = File(main.encode(), 0o644)
        self.listening: list[int] = [self.socket_port()] if socket else self.ports()
        host.links[f"/proc/{SSHD_PID}/exe"] = "/usr/sbin/sshd"
        host.owners[f"/proc/{SSHD_PID}"] = 0
        host.on(("ss",), self._ss)
        host.on(("sshd", "-t"), self._check)
        host.on(("sshd", "-T"), self._dump)
        host.on(("systemctl", "is-enabled", "--quiet", "ssh.socket"), lambda a, s: Done(0 if self.socket else 1, "", ""))
        host.on(("systemctl", "list-unit-files", "--no-legend"), self._unit_files)
        host.on(("systemctl", "daemon-reload"), lambda a, s: Done(0, "", ""))
        host.on(("systemctl", "stop"), lambda a, s: Done(0, "", ""))
        host.on(("systemctl", "restart"), self._restart)
        host.on(("omv-confdbadm", "read"), self._omv)

    def put(self, name, text, mode=0o644):
        """Положить drop-in конфига `name`."""
        self.host.files[f"{SSHD_DROPINS}/{name}"] = File(text.encode(), mode)

    def text(self, path=SSHD_MAIN):
        return self.host.files[path].data.decode("utf-8", "replace")

    def configs(self):
        return {p: f.data for p, f in self.host.files.items() if p == SSHD_MAIN or p.startswith(SSHD_DROPINS + "/")}

    def ports(self):
        """Порты, которые sshd применил бы из конфига (как `sshd -T`)."""
        if self.effective is not None:
            return list(self.effective)
        import re
        found = []
        for path in sorted(self.configs(), key=lambda p: (p != SSHD_MAIN, p)):
            found += [int(m.group(1)) for m in re.finditer(r"(?mi)^\s*Port\s+(\d+)", self.text(path))]
        return list(dict.fromkeys(found)) or [22]

    def socket_port(self):
        import re
        if SSHD_SOCKET_DROPIN not in self.host.files:
            return 22
        return int(re.findall(r"(?m)^ListenStream=(\d+)", self.text(SSHD_SOCKET_DROPIN))[-1])

    def runs(self, *prefix):
        """argv запусков, начинающихся с `prefix`, по порядку."""
        return [c for c in self.host.commands() if c[:len(prefix)] == tuple(prefix)]

    def _ss(self, argv, stdin):
        if argv[-1].startswith("sport = :"):
            port = int(argv[-1].rsplit(":", 1)[1])
            if port in self.busy:
                who = f' users:(("{self.busy[port]}",pid=1,fd=6))' if self.busy[port] else ""
                return Done(0, f"udp UNCONN 0 0 0.0.0.0:{port} 0.0.0.0:*{who}\n", "")
            if port in self.listening:
                return Done(0, f'tcp LISTEN 0 128 0.0.0.0:{port} 0.0.0.0:* users:(("sshd",pid={SSHD_PID},fd=3))\n', "")
            return Done(0, "", "")
        who = '("systemd",pid=1,fd=40)' if self.socket else f'("sshd",pid={SSHD_PID},fd=3)'
        return Done(0, "".join(f"LISTEN 0 128 0.0.0.0:{p} 0.0.0.0:* users:({who})\n" for p in self.listening)
                    + self.extra, "")

    def _check(self, argv, stdin):
        return Done(0, "", "") if self.check_ok else Done(1, "", "Bad configuration option\n")

    def _dump(self, argv, stdin):
        return Done(0, "".join(f"port {p}\n" for p in self.ports()) + "permitrootlogin no\n", "")

    def _unit_files(self, argv, stdin):
        return Done(0, f"{argv[-1]} enabled enabled\n" if argv[-1] in self.units else "", "")

    def _restart(self, argv, stdin):
        if self.fail_restart > 0:
            self.fail_restart -= 1
            return Done(1, "", f"Job for {argv[-1]} failed.\n")
        if self.silent:
            self.listening = []
        elif argv[-1] == "ssh.socket":
            self.listening = [self.socket_port()]
        else:
            self.listening = self.ports()
        return Done(0, "", "")

    def _omv(self, argv, stdin):
        if self.omv is None:
            raise ApiError("unavailable", {"cmd": "omv-confdbadm"})
        if argv[-1] not in self.omv:
            return Done(1, "", "No such data model\n")
        return Done(0, json.dumps(self.omv[argv[-1]]) + "\n", "")


class ZoneNet:
    """Пространство гостевой зоны резерва за подставным хостом: интерфейсы AWG
    внутри него и состояние зоны файлом хоста.

    - `ip netns exec <зона> awg show <имя> dump` печатает строку интерфейса и
      пиров из `peers[имя]`; интерфейса нет — код 1, как у настоящего;
    - `ip -n <зона> link del <имя>` снимает интерфейс (нет его — код 1);
      `ip -n <зона> link show dev <имя>` — код 0, если он есть;
    - `fail` — ответ (`Done` или отказ хоста) на любой запуск в пространстве
      вместо обычного; `stuck` — имена, которые `link del` не снимает (код 2).
    `asked` — имена, чьи счётчики спросили; `deleted` — снятые, по порядку.

        zone = ZoneNet(host).clones("awg0")
        zone.put("awg0", ("pubA", "10.8.1.2/32", 100, 200))
    """

    def __init__(self, host):
        from awgbot.core.zone import ops as Z
        self.host = host
        self.zone = Z.ZONE
        self.state_path = f"{Z.STATE_DIR}/state.json"
        self.peers: dict[str, list[tuple[str, str, int, int, int]]] = {}
        self.fail = None
        self.stuck: set[str] = set()
        self.asked: list[str] = []
        self.deleted: list[str] = []
        host.on(("ip", "netns", "exec", self.zone, "awg", "show"), self._show)
        host.on(("ip", "-n", self.zone, "link", "del"), self._del)
        host.on(("ip", "-n", self.zone, "link", "show", "dev"), self._present)

    def clones(self, *names):
        """Клоны в состоянии зоны (`state.json` — его пишет скрипт зоны); без имён — файла нет."""
        if names:
            body = {"phase": "serving", "iface": names[0], "ifaces": " ".join(names)}
            self.host.files[self.state_path] = File(json.dumps(body).encode("utf-8"), 0o644)
        else:
            self.host.files.pop(self.state_path, None)
        return self

    def put(self, iface, *peers):
        """Интерфейс в зоне с пирами `(начало ключа, разрешённые адреса, принято,
        отправлено[, рукопожатие])`; рукопожатие 0 — пир не подключался (краткая строка)."""
        self.peers[iface] = [(wgkey(p[0]), p[1], int(p[2]), int(p[3]), int(p[4]) if len(p) > 4 else 1800000000)
                             for p in peers]
        return self

    def drop(self, iface):
        self.peers.pop(iface, None)
        return self

    def _failed(self, argv, stdin):
        if isinstance(self.fail, BaseException):
            raise self.fail
        return self.fail

    def _show(self, argv, stdin):
        iface = argv[6]
        self.asked.append(iface)
        if self.fail is not None:
            return self._failed(argv, stdin)
        if iface not in self.peers:
            return Done(1, "", "Unable to access interface: No such device")
        lines = ["\t".join(["(hidden)", "(hidden)", "51820", "off"])]
        for pub, allowed, rx, tx, hs in self.peers[iface]:
            if hs:
                lines.append("\t".join([pub, "(none)", "203.0.113.5:1", allowed, str(hs), str(rx), str(tx), "25"]))
            else:
                lines.append("\t".join([pub, "(none)", "(none)", allowed, "off"]))
        return Done(0, "\n".join(lines) + "\n", "")

    def _del(self, argv, stdin):
        iface = argv[5]
        if self.fail is not None:
            return self._failed(argv, stdin)
        if iface in self.stuck:
            return Done(2, "", "RTNETLINK answers: Device or resource busy")
        if self.peers.pop(iface, None) is None:
            return Done(1, "", f'Cannot find device "{iface}"')
        self.deleted.append(iface)
        return Done(0, "", "")

    def _present(self, argv, stdin):
        return Done(0 if argv[6] in self.peers else 1, "", "")


@dataclass(frozen=True)
class OpenLaunch:
    """Один запуск процесса открытия резерва: команда `systemd-run`, путь входа и
    его байты (как их записал core), путь второй строки (`None` — её не ждут)."""
    argv: tuple[str, ...]
    input: str
    data: bytes
    line: str | None

    def props(self) -> dict[str, list[str]]:
        """Свойства `-p KEY=VALUE` команды: ключ → все значения по порядку."""
        out: dict[str, list[str]] = {}
        for i, a in enumerate(self.argv[:-1]):
            if a == "-p":
                k, _, v = self.argv[i + 1].partition("=")
                out.setdefault(k, []).append(v)
        return out

    def args(self) -> tuple[str, ...]:
        """Аргументы после пути установщика: `("reserve", "open", "--input", …)`."""
        return self.argv[self.argv.index(AWG_BOT) + 1:]


class OpenUnit:
    """Юнит процесса открытия резерва (`awg-bot-rsvopen`) за подставным хостом.

    - `systemd-run … --unit=awg-bot-rsvopen …` — запуск: в `launches` ложится
      `OpenLaunch` со входом, который core записал файлом; `fail` — ответ
      (`Done` или отказ хоста) вместо обычного;
    - `systemctl show awg-bot-rsvopen.service` — свойства по `rc`: не запускался —
      юнита нет; `None` — работает; 0 — завершился успешно (юнит «active/exited»,
      как с `--remain-after-exit`); иначе — `failed` с этим кодом; `gone` — процесс
      умер (итог `signal`), когда `rc` не задан;
    - `systemctl stop awg-bot-rsvopen.service` — в `stops`;
    - `systemctl is-active awg-bot-guest.service` — состояние юнита гостя `guest`
      (`inactive`, пока тест не сказал иначе): запуск открытия хранилище гостя
      монтирует заново только при неработающем госте.
    `on_launch`, `on_stop` — что сделать тесту в момент запуска и остановки.
    Вторая строка, которую core положил процессу, — `line_of(запуск)`."""

    UNIT = "awg-bot-rsvopen"

    def __init__(self, host, *, on_launch=None, on_stop=None):
        self.host = host
        self.launches: list[OpenLaunch] = []
        self.rc: int | None = None
        self.gone = False
        self.fail = None
        self.stops = 0
        self.on_launch = on_launch
        self.on_stop = on_stop
        self.guest = "inactive"
        host.on(("systemd-run",), self._run)
        host.on(("systemctl", "is-active", "awg-bot-guest.service"),
                lambda argv, stdin: Done(0 if self.guest == "active" else 3, self.guest + "\n", ""))
        host.on(("systemctl", "show", f"{self.UNIT}.service"), self._show)
        host.on(("systemctl", "stop", f"{self.UNIT}.service"), self._stop)

    def line_of(self, launch: OpenLaunch) -> bytes | None:
        """Вторая строка, которую core положил процессу (`None` — ещё нет)."""
        got = self.host.files.get(launch.line) if launch.line else None
        return got.data if got is not None else None

    def _run(self, argv, stdin):
        if f"--unit={self.UNIT}" not in argv:
            return Done(0, "", "")
        if isinstance(self.fail, BaseException):
            raise self.fail
        if self.fail is not None:
            return self.fail
        entry = argv[argv.index("--input") + 1]
        line = argv[argv.index("--line") + 1] if "--line" in argv else None
        self.launches.append(OpenLaunch(tuple(argv), entry, self.host.files[entry].data, line))
        if self.on_launch is not None:
            self.on_launch()
        return Done(0, "", "")

    def _show(self, argv, stdin):
        if not self.launches:
            props = {"LoadState": "not-found", "ActiveState": "inactive", "SubState": "dead", "Result": "success",
                     "ExecMainStatus": "0"}
        elif self.rc is None and not self.gone:
            props = {"LoadState": "loaded", "ActiveState": "active", "SubState": "running", "Result": "success",
                     "ExecMainStatus": "0"}
        elif self.rc is None:
            props = {"LoadState": "loaded", "ActiveState": "failed", "SubState": "failed", "Result": "signal",
                     "ExecMainStatus": "9"}
        elif self.rc == 0:
            props = {"LoadState": "loaded", "ActiveState": "active", "SubState": "exited", "Result": "success",
                     "ExecMainStatus": "0"}
        else:
            props = {"LoadState": "loaded", "ActiveState": "failed", "SubState": "failed", "Result": "exit-code",
                     "ExecMainStatus": str(self.rc)}
        return Done(0, "".join(f"{k}={v}\n" for k, v in props.items()), "")

    def _stop(self, argv, stdin):
        self.stops += 1
        if self.on_stop is not None:
            self.on_stop()
        return Done(0, "", "")


def wgkey(tag: str) -> str:
    """Заглушка открытого ключа по форме WireGuard (43 знака base64 и «=») с
    узнаваемым началом `tag`: core не отдаёт пиров с ключом не по форме, а по
    началу ключа тест узнаёт пира в журнале (там — первые 8 знаков)."""
    import re
    assert re.fullmatch(r"[A-Za-z0-9+/]{1,43}", tag), tag
    return tag + "A" * (43 - len(tag)) + "="


def wg_form_keys(monkeypatch, state):
    """`fake_awg` (`state` — его состояние) выдаёт ключи устройств по форме
    WireGuard: `D001AAAA…=`, `D002AAAA…=` — сверка идёт через core, и ключ
    `pub1` у него не пир."""
    from awgbot.infra import awg

    def gen_keypair():
        state._n += 1
        priv, pub = wgkey(f"K{state._n:03d}"), wgkey(f"D{state._n:03d}")
        state.privpub[priv] = pub
        return priv, pub
    monkeypatch.setattr(awg, "gen_keypair", gen_keypair, raising=False)


def watch_conf_reads(monkeypatch):
    """Чтения конфига интерфейса процессом бота (`awg.read_file` и чтение без
    программы `awg.read_local`, пути `*.conf`) — в список, и отказом, как у
    нечитаемого файла; прочие пути — как были. Тест утверждает, что список
    пуст: закрытый ключ интерфейса в бота не попал."""
    from awgbot.infra import awg
    seen: list[str] = []

    def watched(before):
        def read(path):
            if str(path).endswith(".conf"):
                seen.append(str(path))
                raise awg.AwgError(f"бот сам читает конфиг интерфейса: {path}")
            return before(path)
        return read
    monkeypatch.setattr(awg, "read_file", watched(awg.read_file), raising=False)
    monkeypatch.setattr(awg, "read_local", watched(awg.read_local), raising=False)
    return seen


def _test_awg_dir():
    """Каталог AWG теста на момент чтения; каталог по умолчанию — `None` (машина прогона)."""
    from awgbot.common import config
    from awgbot.core.iface.ops import AWG_DIR
    return None if config.AWG_DIR.rstrip("/") == AWG_DIR else config.AWG_DIR


def on_disk(root, real):
    """Активному `LocalCore` (`coreclient` теста): файлы каталога `root` хоста — с
    настоящего каталога `real`. Для обвязок, которые кладут файлы хоста на диск теста
    (выданные шлюзовые стороны вместо `/root`)."""
    from awgbot.infra import coreclient
    coreclient.caller().disk(root, real)


class LocalCore:
    """Core в том же процессе для прежнего кода, который зовёт его через
    `awgbot.infra.coreclient` (`coreclient.use(LocalCore())`).

    Собирается при первом вызове — тест, который core не зовёт, ничего не
    платит. Над подставным хостом, ядром блокировок `kernel`, таблицей
    транзита `route` (`RouteKernel`), таблицей файервола хоста `guard`
    (`GuardKernel`; из коробки её нет) и таблицей перехвата DNS `dns`
    (`DnsKernel`, генератор — в каталоге `SCRIPTS`; обвязка маршрутизации из
    коробки не закреплена — `dns.deploy()`), фактами хоста `facts`
    (`HostFacts`: резолвер, его юнит, пинг), таблицей учёта РФ-трафика `acct`
    (`AcctKernel`; из коробки её нет), помощниками локальной сети шлюза `lan`
    (`LanHelpers`; из коробки их на диске нет — `lan.put()`), развёртыванием обвязки
    и скриптами резолверов `setup` (`SetupScripts`), пространством зоны резерва `zonenet`
    (`ZoneNet`: клоны и стороны линков слотов); клиент класса `client`
    (`agent`, как у прежнего процесса на хосте; до первого вызова тест может
    назвать другой — процесс открытия резерва), а часть привета называет сам
    клиент прежнего кода (`coreclient.own_part`). `calls` — имена вызванных операций.

    Каталог конфигов AWG у core — `config.AWG_DIR` на момент сборки, как у
    юнита core на хосте (тот же каталог, что у бота). Конфигов интерфейсов из
    коробки нет: тест, которому нужен интерфейс, кладёт его сам (`awg()`), а
    тест, который его не ждал, получает отказ core, а не чужой конфиг."""

    def __init__(self, *, legacy=(), root=None):
        import threading
        self.host = FakeHost(scripts=(SCRIPTS,), helpers=(*LAN_HELPERS, AWG_BOT))
        self.host.files[AWG_BOT] = File(b"", 0o755)   # установщик поставки на месте, как на установленном хосте
        self.update_keys = None                    # каталог ключей подписи выпусков; не назван — ключей нет
        self.lan = LanHelpers(self.host)           # помощники локальной сети шлюза: из коробки их на диске нет
        self.kernel = Kernel(self.host, legacy=legacy)
        self.guard = GuardKernel(self.host, stdin=False)   # таблица файервола хоста: из коробки её нет
        self.route = RouteKernel(self.host, other=self.kernel.nft_load)   # таблица транзита и её прежняя обвязка
        self.host.on(NFT_LOAD, self._load)         # `nft -f -`: таблица файервола — своему ядру, прочее — как было
        self.acct = AcctKernel()                   # таблица учёта РФ-трафика: из коробки её нет
        self.host.on(ACCT_LIST, self.acct.nft_list)
        self.host.on(ACCT_CHECK, self._check)      # `nft -c -f -`: текст учёта — его ядру, прочее — таблице файервола
        self.dns = DnsKernel(self.host)            # таблица перехвата DNS: из коробки нет ни её, ни обвязки
        self.facts = HostFacts(self.host)          # резолвер со сборкой nftset и его юнит, пинг без ответов
        self.setup = SetupScripts(self.host, dns=self.dns, facts=self.facts)   # развёртывание обвязки, скрипты резолверов
        self.zonenet = ZoneNet(self.host)          # пространство зоны резерва: из коробки в нём ни клонов, ни линков
        self.client = "agent"                      # класс клиента у core — как у прежнего процесса на хосте
        self.calls = []
        self._root = root
        self._awg = None
        self._built = None
        self._link = None
        self._lock = threading.Lock()

    def installer(self):
        """Команды установщика, которые core отдал хосту (`installer_runs`)."""
        return installer_runs(self.host)

    def _load(self, argv, stdin):
        """`nft -f -`: таблица файервола хоста (её текст не только ASCII) — своему
        ядру, остальное — ядру транзита, а через него набору блокировок."""
        if b"table inet awg_bot_guard" in (stdin or b""):
            return self.guard.nft_stdin(argv, stdin)
        if self.acct.ours(stdin):
            return self.acct.nft_load(argv, stdin)
        return self.route.nft_load(argv, stdin)

    def _check(self, argv, stdin):
        if self.acct.ours(stdin):
            return self.acct.nft_check(argv, stdin)
        return self.guard.nft_check(argv, stdin)

    @property
    def via(self):
        return "core"

    @property
    def core(self):
        """Собранный core (`restore`, `check`, `dispatcher`)."""
        self._ensure()
        return self._built

    def awg(self):
        """Интерфейсы AWG подставного хоста (`Awg`) в каталоге `config.AWG_DIR`
        на момент первого вызова — том же, что получит core."""
        from awgbot.common import config
        if self._awg is None:
            self._awg = Awg(self.host, awg_dir=config.AWG_DIR)
        return self._awg

    def _ensure(self):
        from awgbot.proto.transport.inproc import InProc
        with self._lock:
            if self._link is None:
                from awgbot.common import config
                self._built = core_over(self.host, self._root, awg_dir=config.AWG_DIR, scripts=SCRIPTS,
                                        update_keys=self.update_keys)
                # Конфиги, которые тест положил настоящими файлами в свой каталог AWG (там их прежде читал
                # сам процесс), core видит в каталоге, с которым собран, — и когда тест сменил каталог
                # позже. Каталог по умолчанию — не тестовый: файлов машины прогона core не видит
                self.host.disk.setdefault(config.AWG_DIR, _test_awg_dir)
                # класс — тот, что core выдал бы процессу (`client`), часть — та, что назвал бы
                # сам клиент прежнего кода (`coreclient.own_part`): подменять её здесь — значит не
                # увидеть, что клиент назвался не той частью (процесс открытия резерва)
                from awgbot.infra import coreclient
                link = InProc(self._built.dispatcher, client=self.client, part=coreclient.own_part(), via="core")
                link.hello()
                self._link = link
            return self._link

    def disk(self, root, real):
        """Файлы каталога `root` подставного хоста, которых нет в памяти, — с настоящего
        каталога `real` (тест кладёт туда файлы, которые прежде читал сам процесс)."""
        self.host.disk[str(root)] = str(real)

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        link = self._ensure()
        self.calls.append(method)
        return link.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)
