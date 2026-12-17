"""Подставная система для тестов службы хоста: корень хоста во временном каталоге,
подставные программы в его каталогах программ и подставные файлы `/proc`, `/sys`, `/etc`.

Служба хоста запускает программы сама и ищет их только в системных каталогах (`PATH`
процесса на поиск не влияет — правило исполнителя). Поэтому программа теста — настоящий
исполняемый файл в каталогах программ подставного корня (`usr/sbin`, `usr/bin`, `sbin`,
`bin`), а корень служба хоста получает из окружения: `env()` — переменные, с которыми её
собирает `assembly.core_dispatcher` (`AWG_CORE_ROOT` — корень, пути службы хоста внутри
него; `AWG_CORE_*` — её каталоги логическими путями).

    system = FakeSystem(tmp_path)
    system.program("ss", out="LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\\n")
    system.program("systemctl", args=["restart"], code=1, err="Job failed\\n")
    system.file("/proc/uptime", "4242.17 100.00\\n")
    ...                                   # вызов операции (`client.CoreCaller`)
    assert [c.argv for c in system.calls("systemctl")] == [...]

Ответ программы задаётся правилом (`rules.py`): вывод, код, задержка, ворота, «не отвечает».
Журнал вызова пишется до ответа: `wait_started` ждёт факта запуска, а не времени.

Исполняемая программа на диске корня — ссылка на один общий запускатель (`launcher`): он по
своему пути находит каталог состояния системы и имя правил программы. Новый исполняемый
файл система в первый запуск проверяет сама (на macOS — десятые доли секунды), и сжатый
множителем срок службы хоста проигрывал бы эту гонку; запуск через ссылку на уже
запускавшийся файл её не ждёт. Неисполняемая программа (`unstartable`) — свой файл.

Файлы, ссылки и программы ложатся подменой (`_swap`): служба хоста, читающая путь в этот миг,
видит прежнее или новое, а не состояние, которого тест не просил («файла нет», «права ещё
прежние»).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from tests5.kit.core import rules

KIT = Path(__file__).resolve().parent
PROGRAM_DIRS = ("usr/sbin", "usr/bin", "sbin", "bin")       # каталоги программ корня, где лежит каждая
SCRIPTS = "/opt/awg-bot/install"                             # каталог скриптов поставки (логический путь)
BOT_CONF = "/etc/awg-bot/bot"                                # каталог части бота
AGENT_CONF = "/etc/awg-bot/agent"
AGENT_DATA = "/var/lib/awg-agent"
CORE_STATE = "/var/lib/awg-core"
AWG_DIR = "/etc/amnezia/amneziawg"
SKELETON = ("proc", "sys", "etc", "run", "var/lib", "root", "lib/modules", "dev", "tmp", SCRIPTS.lstrip("/"),
            AWG_DIR.lstrip("/"), CORE_STATE.lstrip("/"), BOT_CONF.lstrip("/"))
WAIT_S = 30.0                                                # потолок ожидания факта — дольше тест падает
NAMES = "fakeprog-names.json"                                # в каталоге состояния: путь программы → имя правил
WARM_ENV = "AWG_FAKEPROG_WARM"                               # запускатель с ней только прогревается и выходит
_LAUNCHER = f"""#!{sys.executable} -I
import json, os, sys
if os.environ.get({WARM_ENV!r}):
    sys.exit(0)
here = os.path.abspath(sys.argv[0])
up = os.path.dirname(here)
while True:
    names = os.path.join(up, "prog", {NAMES!r})
    root = os.path.join(up, "root")
    if os.path.isfile(names) and here.startswith(root + os.sep):
        break
    if os.path.dirname(up) == up:
        sys.exit("подставная программа вне подставного корня: " + here)
    up = os.path.dirname(up)
with open(names, encoding="utf-8") as f:
    name = json.load(f).get(here[len(root):], os.path.basename(here))
sys.path.insert(0, {str(KIT)!r})
import fakeprog
fakeprog.main([here, os.path.join(up, "prog"), name, *sys.argv[1:]])
"""
_launcher_path: Path | None = None


def launcher() -> Path:
    """Общий исполняемый файл подставных программ — один на интерпретатор и обвязку (во
    временном каталоге системы), прогретый первым запуском."""
    global _launcher_path
    if _launcher_path is None:
        tag = hashlib.sha256(_LAUNCHER.encode("utf-8")).hexdigest()[:16]
        path = Path(tempfile.gettempdir()) / f"awg-core5-fakeprog-{tag}"
        if not path.exists():
            tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            tmp.write_text(_LAUNCHER, encoding="utf-8")
            os.chmod(tmp, 0o755)
            os.replace(tmp, path)
        subprocess.run([str(path)], env={**os.environ, WARM_ENV: "1"}, check=True, capture_output=True)
        _launcher_path = path
    return _launcher_path


@dataclass(frozen=True)
class Call:
    """Запуск подставной программы со слов её журнала."""
    prog: str
    argv: tuple[str, ...]
    stdin: bytes
    env: Mapping[str, str]
    cwd: str
    pid: int
    rule: int | None
    fds: tuple[int, ...]

    @property
    def args(self) -> tuple[str, ...]:
        return self.argv[1:]


def _answer(out: str, err: str, code: int, delay: float, gate: str | None, hang: bool, ignore_term: bool,
            handler: str | None, state: Any) -> dict[str, Any]:
    ans: dict[str, Any] = {"out": out, "err": err, "code": code}
    if delay:
        ans["delay"] = delay
    if gate:
        ans["gate"] = gate
    if hang:
        ans["hang"] = True
    if ignore_term:
        ans["ignore_term"] = True
    if handler:
        ans["handler"] = handler
        ans["state"] = state
    return ans


def answer(out: str = "", err: str = "", code: int = 0, *, delay: float = 0.0, gate: str | None = None,
           hang: bool = False, ignore_term: bool = False, handler: str | None = None,
           state: Any = None) -> dict[str, Any]:
    """Один ответ для `FakeSystem.answers` (очередь ответов одного правила)."""
    return _answer(out, err, code, delay, gate, hang, ignore_term, handler, state)


class FakeSystem:
    """Корень хоста, программы и их журнал. Один на тест (фикстура `core_system`)."""

    def __init__(self, base: Path) -> None:
        self.base = Path(base)
        self.root = self.base / "root"
        self.state = self.base / "prog"
        for sub in SKELETON:
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        for sub in PROGRAM_DIRS:
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        (self.state / rules.GATES).mkdir(parents=True, exist_ok=True)

    # ── окружение службы хоста ───────────────────────────────────────────────
    def env(self, *, role: str = "server") -> dict[str, str]:
        """Окружение, с которым собирается служба хоста над этой системой. Пути `AWG_CORE_*` —
        логические: служба хоста ищет их внутри `AWG_CORE_ROOT`. Роль хоста называется явно
        (умолчания у службы хоста нет): `server` или `gateway`."""
        return {
            "AWG_CORE_ROOT": str(self.root),
            "AWG_CORE_ROLE": role,
            "AWG_CORE_STATE": CORE_STATE,
            "AWG_CORE_AWG_DIR": AWG_DIR,
            "AWG_CORE_SCRIPTS": SCRIPTS + "/",
            "AWG_CORE_BOT_CONF": BOT_CONF,
            "AWG_CORE_AGENT_CONF": AGENT_CONF,
            "AWG_CORE_AGENT_DATA": AGENT_DATA,
            "AWG_CORE_SOCK": "/run/awg-core/core.sock",
            # агент не бывает root: прогон от root берёт для агента чужой номер
            "AWG_CORE_AGENT_UID": str(os.getuid() or 65534),
        }

    # ── пути ─────────────────────────────────────────────────────────────────
    def path(self, logical: str) -> Path:
        """Настоящий путь файла хоста `logical` (абсолютного, как его видит служба хоста)."""
        if not logical.startswith("/"):
            raise ValueError(f"путь хоста — абсолютный: {logical!r}")
        return self.root / logical.lstrip("/")

    def logical(self, path: str | os.PathLike[str]) -> str:
        """Путь хоста, как его назвала служба хоста: под корнем — логический, иначе как есть
        (в отказах `data.path` служба хоста вправе называть любой из двух)."""
        text = os.fspath(path)
        root = str(self.root)
        return text[len(root):] or "/" if text == root or text.startswith(root + "/") else text

    # ── файлы ────────────────────────────────────────────────────────────────
    def _swap(self, real: Path, make: Callable[[Path], object]) -> None:
        """Положить `real` подменой: новое готовится в своём каталоге системы (вне корня хоста —
        служба хоста не видит временного имени) и встаёт на место одним переименованием. Служба
        хоста, читающая путь в этот миг, видит прежнее или новое — не «файла нет», не
        недописанное и не прежние права. «Файла нет» тест делает явно — `remove()`."""
        staging = self.base / "swap"
        staging.mkdir(exist_ok=True)
        tmp = Path(tempfile.mkdtemp(dir=staging)) / "new"
        try:
            make(tmp)
            os.replace(tmp, real)
        finally:
            shutil.rmtree(tmp.parent, ignore_errors=True)

    def file(self, logical: str, data: str | bytes, mode: int = 0o644) -> Path:
        """Файл `logical` с `data` и правами `mode` — подменой (`_swap`); каталог на его месте
        убирается раньше (каталог файлом одним переименованием не заменить)."""
        real = self.path(logical)
        real.parent.mkdir(parents=True, exist_ok=True)
        if real.is_dir() and not real.is_symlink():
            shutil.rmtree(real)
        body = data.encode("utf-8") if isinstance(data, str) else data

        def make(tmp: Path) -> None:
            tmp.write_bytes(body)
            os.chmod(tmp, mode)
        self._swap(real, make)
        return real

    def dir(self, logical: str, mode: int = 0o755) -> Path:
        real = self.path(logical)
        real.mkdir(parents=True, exist_ok=True)
        os.chmod(real, mode)
        return real

    def link(self, logical: str, target: str) -> Path:
        """Ссылка `logical` → `target` (текст ссылки как есть: логический путь хоста) — подменой."""
        real = self.path(logical)
        real.parent.mkdir(parents=True, exist_ok=True)
        self._swap(real, lambda tmp: os.symlink(target, tmp))
        return real

    def unreadable(self, logical: str) -> Path:
        """Файл есть, а не читается. От root права `000` чтению не мешают — тогда на месте
        файла каталог (чтение отказывает `EISDIR`)."""
        real = self.path(logical)
        if os.geteuid() == 0:
            if real.exists() and not real.is_dir():
                real.unlink()
            real.mkdir(parents=True, exist_ok=True)
            return real
        if not real.exists():
            self.file(logical, b"DUMMY\n")
        os.chmod(real, 0)
        return real

    def remove(self, logical: str) -> None:
        real = self.path(logical)
        if real.is_dir() and not real.is_symlink():
            shutil.rmtree(real)
        elif real.is_symlink() or real.exists():
            real.unlink()

    def read(self, logical: str) -> bytes:
        return self.path(logical).read_bytes()

    def exists(self, logical: str) -> bool:
        real = self.path(logical)
        return real.is_symlink() or real.exists()

    def mode(self, logical: str) -> int:
        return stat.S_IMODE(os.lstat(self.path(logical)).st_mode)

    def tree(self, logical: str) -> dict[str, bytes]:
        """Файлы под каталогом `logical` (логические пути → содержимое) — снимок для сравнения
        «до» и «после»."""
        top = self.path(logical)
        found: dict[str, bytes] = {}
        if not top.exists():
            return found
        for dirpath, _dirs, files in os.walk(top):
            for name in files:
                real = Path(dirpath) / name
                found[self.logical(real)] = real.read_bytes() if not real.is_symlink() else b"->" + os.readlink(
                    real).encode()
        return found

    # ── программы ────────────────────────────────────────────────────────────
    def _write_program(self, real: Path, name: str, *, executable: bool = True) -> None:
        """Программа на диске корня — подменой (`_swap`), как и перечень имён: запуск в этот миг
        находит прежнюю программу или новую, а не «программы нет»."""
        real.parent.mkdir(parents=True, exist_ok=True)
        if executable:
            names_file = self.state / NAMES
            names = json.loads(names_file.read_text(encoding="utf-8")) if names_file.exists() else {}
            names[self.logical(real)] = name
            self._swap(names_file, lambda tmp: tmp.write_text(json.dumps(names), encoding="utf-8"))
            self._swap(real, lambda tmp: os.symlink(launcher(), tmp))
            return
        text = (f"#!{sys.executable} -I\n"
                "import sys\n"
                f"sys.argv[1:1] = [{str(self.state)!r}, {name!r}]\n"
                f"sys.path.insert(0, {str(KIT)!r})\n"
                "import fakeprog\n"
                "fakeprog.main(sys.argv)\n")

        def make(tmp: Path) -> None:
            tmp.write_text(text, encoding="utf-8")
            os.chmod(tmp, 0o644)
        self._swap(real, make)

    def program_at(self, logical: str, name: str | None = None, *, executable: bool = True) -> Path:
        """Подставная программа по пути хоста `logical` вне каталогов программ (помощник, которого
        служба хоста зовёт полным путём): отвечает по правилам программы `name` (умолчание — имя
        файла)."""
        real = self.path(logical)
        self._write_program(real, name or real.name, executable=executable)
        return real

    def install(self, name: str) -> None:
        """Программа `name` есть на хосте (во всех каталогах программ); без правил отвечает
        кодом 0 без вывода."""
        for sub in PROGRAM_DIRS:
            self._write_program(self.root / sub / name, name)

    def uninstall(self, name: str) -> None:
        """Программы `name` на хосте нет."""
        for sub in PROGRAM_DIRS:
            real = self.root / sub / name
            if real.is_symlink() or real.exists():
                real.unlink()

    def unstartable(self, name: str) -> None:
        """Программа есть, а не запускается: файл без права исполнения (`EACCES` у `exec`)."""
        for sub in PROGRAM_DIRS:
            self._write_program(self.root / sub / name, name, executable=False)

    def script(self, name: str, *, executable: bool = True) -> Path:
        """Скрипт поставки `name` в каталоге скриптов (отвечает по правилам с `prog=name`)."""
        real = self.path(f"{SCRIPTS}/{name}")
        self._write_program(real, name, executable=executable)
        return real

    def program(self, name: str, out: str = "", err: str = "", code: int = 0, *, args: Sequence[str] = (),
                has: Sequence[str] = (), delay: float = 0.0, gate: str | None = None, hang: bool = False,
                ignore_term: bool = False, handler: str | None = None, state: Any = None,
                install: bool = True) -> None:
        """Ответ программы `name` на вызовы, чьи аргументы начинаются с `args` и содержат `has`
        (самое подробное правило, из равных — позднее). `install=False` — только правило
        (программу ставит `install`/`script` либо её нет вовсе)."""
        self.answers(name, _answer(out, err, code, delay, gate, hang, ignore_term, handler, state),
                     args=args, has=has, install=install)

    def answers(self, name: str, *answers: dict[str, Any], args: Sequence[str] = (), has: Sequence[str] = (),
                install: bool = True) -> None:
        """Очередь ответов одного правила: первый вызов — первый ответ, …; последний повторяется."""
        if not answers:
            raise ValueError("ответов нет")
        found = rules.load(str(self.state))
        found.append({"prog": name, "args": list(args), "has": list(has), "answers": list(answers)})
        rules.save(str(self.state), found)
        if install and not any((self.root / sub / name).exists() for sub in PROGRAM_DIRS) \
                and not self.path(f"{SCRIPTS}/{name}").exists():
            self.install(name)

    def open_gate(self, gate: str) -> None:
        (self.state / rules.GATES / gate).touch()

    # ── журнал ───────────────────────────────────────────────────────────────
    def calls(self, name: str | None = None) -> list[Call]:
        """Запуски по порядку (все или программы `name`)."""
        out = []
        for e in rules.read(str(self.state), rules.JOURNAL):
            if name is not None and e["prog"] != name:
                continue
            out.append(Call(e["prog"], tuple(e["argv"]), base64.b64decode(e["stdin"]), e["env"], e["cwd"],
                            e["pid"], e["rule"], tuple(e.get("fds", ()))))
        return out

    def finished(self, name: str | None = None) -> list[dict[str, Any]]:
        """Вызовы, доведённые до ответа (снятый по сроку строки конца не пишет)."""
        return [e for e in rules.read(str(self.state), rules.DONE) if name is None or e["prog"] == name]

    def programs_run(self) -> list[str]:
        return [c.prog for c in self.calls()]

    def wait_started(self, name: str, count: int = 1, within: float = WAIT_S) -> list[Call]:
        """Ждать, пока программа `name` запустится `count` раз (по журналу, не по времени);
        не дождался за `within` — провал теста."""
        deadline = time.monotonic() + within
        while True:
            found = self.calls(name)
            if len(found) >= count:
                return found
            if time.monotonic() > deadline:
                raise AssertionError(f"программа {name} не запустилась {count} раз за {within} с: {found}")
            time.sleep(0.01)


def alive(pid: int) -> bool:
    """Жив ли процесс (не зомби): снятая по сроку программа обязана быть добита."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as f:
            return f.read().split(") ", 1)[1][:1] != "Z"
    except (OSError, IndexError):
        return True
