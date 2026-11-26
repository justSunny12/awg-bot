"""Сторож договоров модулей: что `api.py` и `model.py` тянут при импорте и что делают.

Договор модуля агента (`agent/**/api.py`, `model.py`) при импорте тянет только
стандартную библиотеку, `proto`, `common` (кроме config и settings) и чужие
договоры — его импортирует чужой процесс ради типов, и база, aiogram или ядро
агента не должны оказаться в этом процессе. Что тянет сверх этого сегодня — в
`contract_imports.txt` рядом («файл → цель»), перечень закрыт в обе стороны и
только убывает. Договор (agent и core) импортируется без побочных действий: в
чистом процессе под `sys.addaudithook` — ни файла вне дерева пакета и стандартной
библиотеки (и ни одного на запись), ни сети, процесса, правки файловой системы,
окружения и базы.

Цена ошибки: процесс, импортировавший договор ради типов, открывает базу, файл
или сокет с чужими правами и в чужом каталоге.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests5.kit.arch import PKG, ROOT, closed_list_problems, contract_imports, data_lines, module_name

LIST = ROOT / "tests5" / "arch" / "contract_imports.txt"
CEILING = 112                                           # строк перечня
# договоры, которые сегодня тянут тяжёлое при импорте: перечень закрыт в обе стороны
HEAVY_LIST = frozenset(data_lines(ROOT / "tests5" / "arch" / "contract_heavy.txt"))


def _agent_contracts() -> list[Path]:
    return [p for name in ("api.py", "model.py") for p in sorted((PKG / "agent").rglob(name))
            if "__pycache__" not in p.parts]


def _found() -> set[str]:
    return {f"{p.relative_to(ROOT).as_posix()} → {hit.split(': ', 1)[1]}"
            for p in _agent_contracts() for hit in contract_imports(p)}


def test_agent_contracts_import_nothing_beyond_the_list():
    """Договор при импорте не тянет ни ядро агента, ни store, ни исполнение — остальное
    только под `if TYPE_CHECKING:` или внутри функций."""
    grown, _ = closed_list_problems(_found(), LIST, CEILING)
    assert not grown, ("договор модуля агента тянет лишнее при импорте — перенеси импорт в функцию "
                       "или под TYPE_CHECKING:\n" + grown)


def test_the_list_holds_no_removed_imports():
    _, gone = closed_list_problems(_found(), LIST, CEILING)
    assert not gone, gone


def test_the_walk_sees_the_agent_contracts():
    """Сторож не зелёный по пустоте: договоров много, и лишний импорт, вписанный в
    настоящий договор, ловится."""
    files = _agent_contracts()
    assert len(files) >= 40, f"договоров агента {len(files)}"
    sample = files[0]
    assert any("awgbot.agent.kernel.db" in h
               for h in contract_imports(sample, sample.read_text(encoding="utf-8") + "\nfrom awgbot.agent.kernel import db\n"))


_FAKE = {
    "agent/__init__.py": "",
    "agent/kernel/__init__.py": "",
    "agent/kernel/db.py": "import sqlite3\n",
    "agent/users/__init__.py": "",
    "agent/users/model.py": "from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\nclass User:\n    id: int\n",
    "agent/users/store.py": "from awgfake.agent.kernel import db\n",
    "agent/devices/__init__.py": "",
    "agent/devices/api.py": textwrap.dedent("""\
        from __future__ import annotations
        from typing import TYPE_CHECKING
        import json
        from awgfake.agent.users.model import User
        from . import model
        if TYPE_CHECKING:
            from awgfake.agent.kernel.db import sqlite3
        try:
            import zlib
        except ImportError:
            zlib = None


        class Api:
            def get(self) -> User:
                from awgfake.agent.users import store
                return store
        """),
    "agent/devices/model.py": "X = 1\n",
    "agent/devices/bad.py": textwrap.dedent("""\
        import yaml
        from awgfake.agent.users import store
        from ..kernel import db
        if True:
            from awgfake.agent.kernel.db import sqlite3
        class Api:
            import aiogram
        X = __import__('awgfake.agent.users.store')
        from awgfake.common import config
        from awgfake.common.settings import get_bool
        from awgfake.common import log
        def f():
            import sqlite3
        """),
    "common/__init__.py": "",
    "common/config.py": "import os\nADMIN_ID = int(os.environ['ADMIN_ID'])\n",
    "common/settings.py": "",
    "common/log.py": "",
}


@pytest.fixture
def fake_tree(tmp_path):
    for rel, text in _FAKE.items():
        path = tmp_path / "awgfake" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "awgfake" / "__init__.py").write_text("", encoding="utf-8")
    return tmp_path


def test_the_contract_scan_allows_the_contract_and_catches_the_rest(fake_tree):
    """Сторож сторожа: договор со стандартной библиотекой, чужой моделью,
    своей моделью, TYPE_CHECKING и ленивым импортом в функции — чист; импорт
    стороннего пакета, store, ядра (в том числе в `if`, в теле класса и
    строкой) — ловится, импорт внутри функции — нет."""
    root = fake_tree
    good = root / "awgfake" / "agent" / "devices" / "api.py"
    assert contract_imports(good, root=root, prefix="awgfake") == []
    bad = root / "awgfake" / "agent" / "devices" / "bad.py"
    hits = [h.split(": ")[1] for h in contract_imports(bad, root=root, prefix="awgfake")]
    assert hits == ["yaml", "awgfake.agent.users.store", "awgfake.agent.kernel.db",
                    "awgfake.agent.kernel.db", "aiogram", "awgfake.agent.users.store",
                    "awgfake.common.config", "awgfake.common.settings"], hits


def test_an_agent_contract_itself_does_not_take_core_contracts():
    """Агенту договоры core можно, а его собственным договорам (`api.py`, `model.py`) — нет: их
    импортирует чужой процесс, и core доехал бы до него следом."""
    from tests5.kit.arch import breaks
    path = PKG / "agent" / "zzdev" / "api.py"
    src = "from awgbot.core.zziface import api as iface_api\nfrom awgbot.core.zziface.model import Peer\n"
    hits = [h.split(": ")[1] for h in contract_imports(path, src)]
    assert len(hits) == 2 and hits[0] == "awgbot.core.zziface.api" and hits[1].startswith("awgbot.core.zziface.model"), hits
    assert breaks("awgbot.agent.zzdev.api", "awgbot.core.zziface.api") is None, "направление частей это позволяет"


HEAVY = ("sqlite3", "_sqlite3", "aiogram")


def heavy_after_import(module: str, path: Path, prefix: str = "awgbot") -> list[str]:
    """Что тяжёлого оказалось в `sys.modules` чистого процесса после импорта модуля."""
    code = textwrap.dedent(f"""
        import importlib, json, sys
        importlib.import_module({module!r})
        heavy = {HEAVY!r}
        own = ({prefix + '.agent.kernel'!r}, {prefix + '.common.config'!r}, {prefix + '.common.settings'!r})
        print(json.dumps(sorted(m for m in sys.modules
              if m in heavy or m.split('.')[0] in heavy or any(m == o or m.startswith(o + '.') for o in own))))
    """)
    r = subprocess.run([sys.executable, "-c", code], cwd=path, capture_output=True, text=True, timeout=60,
                       env={"PYTHONPATH": str(path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, f"{module}: импорт упал\n{r.stderr[-2000:]}"
    return json.loads(r.stdout)


@pytest.mark.parametrize("path", _agent_contracts(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_importing_an_agent_contract_pulls_in_nothing_heavy(path):
    """База, aiogram, ядро агента и config/settings в чужой процесс через договор не попадают."""
    heavy = heavy_after_import(module_name(path), ROOT)
    rel = path.relative_to(ROOT).as_posix()
    if rel in HEAVY_LIST:
        assert heavy, f"{rel} больше ничего не тянет — сними строку из tests5/arch/contract_heavy.txt"
        return
    assert heavy == [], f"{rel} при импорте тянет {heavy}"


def test_the_agent_package_itself_imports_light():
    """Пакет agent — родитель каждого договора: его `__init__` тоже ничего не тянет."""
    assert heavy_after_import("awgbot.agent", ROOT) == []


def test_the_heavy_import_check_sees_a_contract_that_drags_the_kernel(fake_tree):
    """Сторож сторожа на подставном пакете: чистый договор — пусто; договор,
    импортирующий store (а тот — ядро с sqlite3), — ловится."""
    assert heavy_after_import("awgfake.agent.devices.api", fake_tree, "awgfake") == []
    (fake_tree / "awgfake" / "agent" / "devices" / "model.py").write_text(
        "from awgfake.agent.users import store\n", encoding="utf-8")
    heavy = heavy_after_import("awgfake.agent.devices.model", fake_tree, "awgfake")
    assert "sqlite3" in heavy and "awgfake.agent.kernel.db" in heavy, heavy
    (fake_tree / "awgfake" / "agent" / "users" / "model.py").write_text(
        "from awgfake.common import settings\n", encoding="utf-8")
    assert heavy_after_import("awgfake.agent.users.model", fake_tree, "awgfake") == ["awgfake.common.settings"]


# ── договор импортируется без побочных действий ─────────────────────────────
#
# Имена в sys.modules видят только то, что договор потянул за собой; открытие
# файла, запуск процесса, сокет или база на уровне модуля проходят мимо. Поэтому
# договор импортируется в чистом процессе под `sys.addaudithook`: крюк записывает
# запретное событие и тут же его отменяет (исключением), так что проверка сама
# ничего не открывает, не запускает и не создаёт.

SIDE_EVENTS = (
    "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
    "socket.gethostbyname",
    "subprocess.Popen", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "os.system",
    "os.kill",
    "os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.symlink", "os.link", "os.truncate",
    "os.chmod", "os.chown", "os.utime", "os.putenv", "os.unsetenv",
    "shutil.rmtree", "shutil.copyfile", "shutil.copytree", "shutil.move",
    "sqlite3.connect",
)

_SIDE_PROBE = textwrap.dedent("""
    import importlib, json, os, sys, sysconfig
    module, pkgdir = sys.argv[1], os.path.realpath(sys.argv[2])
    std = {os.path.realpath(sysconfig.get_paths()[k]) for k in ("stdlib", "platstdlib")}
    events = set(json.loads(sys.argv[3]))
    seen = []
    WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

    def under(p, base):
        return p == base or p.startswith(base + os.sep)

    def hook(event, args):
        if event == "open":
            path, mode, flags = args
            if isinstance(path, int):
                return
            p = os.path.realpath(os.fsdecode(path))
            write = any(c in (mode or "") for c in "wax+") or bool((flags or 0) & WRITE)
            if write or not (under(p, pkgdir) or any(under(p, s) for s in std)):
                seen.append(f"open {p} ({'запись' if write else 'чтение'})")
                raise PermissionError("побочное действие при импорте договора")
        elif event in events:
            seen.append(event)
            raise PermissionError("побочное действие при импорте договора")

    sys.addaudithook(hook)
    try:
        importlib.import_module(module)
    except BaseException as e:                       # отменённое действие роняет импорт — это и есть находка
        if not seen:
            seen.append(f"импорт упал: {type(e).__name__}: {e}")
    print(json.dumps(seen))
""")


def contract_side_effects(module: str, path: Path, prefix: str = "awgbot") -> list[str]:
    """Что договор делает при импорте: открытие файла вне дерева пакета и стандартной
    библиотеки (и любое на запись), сеть, процессы, правка файловой системы и окружения,
    база. Пусто — ничего."""
    r = subprocess.run([sys.executable, "-c", _SIDE_PROBE, module, str(path / prefix), json.dumps(SIDE_EVENTS)],
                       cwd=path, capture_output=True, text=True, timeout=60,
                       env={"PYTHONPATH": str(path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, f"{module}: проба упала\n{r.stderr[-2000:]}"
    return json.loads(r.stdout.strip().splitlines()[-1])


def _all_contracts() -> list[Path]:
    return [p for part in ("agent", "core") for name in ("api.py", "model.py")
            for p in sorted((PKG / part).rglob(name)) if "__pycache__" not in p.parts]


@pytest.mark.parametrize("path", _all_contracts(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_importing_a_contract_has_no_side_effects(path):
    """Договор импортирует чужой процесс ради типов и сигнатур: файл, сокет, процесс или
    база при импорте сработают там — с его правами и в его каталоге."""
    effects = contract_side_effects(module_name(path), ROOT)
    assert effects == [], f"{path.relative_to(ROOT)} при импорте делает: {effects}"


_SIDE_GOOD = textwrap.dedent("""\
    from __future__ import annotations
    import json, enum
    from dataclasses import dataclass
    from pathlib import Path
    from . import model
    SCHEMA = Path(__file__).with_name("shape.json").read_text(encoding="utf-8")
    """)


@pytest.fixture
def side_tree(tmp_path):
    pkg = tmp_path / "awgzz" / "agent" / "zzdev"
    pkg.mkdir(parents=True)
    for d in (tmp_path / "awgzz", tmp_path / "awgzz" / "agent", pkg):
        (d / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "model.py").write_text("from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\n"
                                  "class Dev:\n    id: int\n", encoding="utf-8")
    (pkg / "shape.json").write_text("{}", encoding="utf-8")
    (pkg / "api.py").write_text(_SIDE_GOOD, encoding="utf-8")
    return tmp_path


def test_a_clean_contract_has_no_side_effects(side_tree):
    """Сторож сторожа, зелёная сторона: стандартная библиотека, своя модель и
    чтение файла из дерева пакета — не побочные действия."""
    assert contract_side_effects("awgzz.agent.zzdev.api", side_tree, "awgzz") == []


@pytest.mark.parametrize("line, event", [
    ("open('/etc/hosts').read()", "open /"),
    ("open(Path(__file__).with_name('log.txt'), 'w')", "(запись)"),
    ("import os; os.open(str(Path(__file__).with_name('x')), os.O_WRONLY | os.O_CREAT)", "(запись)"),
    ("import os; os.makedirs(str(Path(__file__).with_name('cache')))", "os.mkdir"),
    ("import os; os.rename(str(Path(__file__).with_name('shape.json')), 'x')", "os.rename"),
    ("import os; os.remove(str(Path(__file__).with_name('shape.json')))", "os.remove"),
    ("import subprocess; subprocess.run(['true'])", "subprocess.Popen"),
    ("import os; os.system('true')", "os.system"),
    ("import os; os.execv('/bin/true', ['true'])", "os.exec"),
    ("import os; os.fork()", "os.fork"),
    ("import socket; socket.socket().connect(('192.0.2.1', 9))", "socket.connect"),
    ("import socket; socket.socket().bind(('127.0.0.1', 0))", "socket.bind"),
    ("import sqlite3; sqlite3.connect(':memory:')", "sqlite3.connect"),
    ("import os; os.environ['AWG_X'] = '1'", "os.putenv"),
])
def test_the_side_effect_probe_catches_each_action(side_tree, line, event):
    """Сторож сторожа: каждое побочное действие на уровне модуля договора ловится с
    названием события и отменяется крюком до того, как случится."""
    api = side_tree / "awgzz" / "agent" / "zzdev" / "api.py"
    api.write_text(_SIDE_GOOD + line + "\n", encoding="utf-8")
    effects = contract_side_effects("awgzz.agent.zzdev.api", side_tree, "awgzz")
    assert any(event in e for e in effects), (line, effects)
    assert sorted(p.name for p in api.parent.iterdir() if p.name != "__pycache__") == [
        "__init__.py", "api.py", "model.py", "shape.json"], "крюк отменил действие — в дереве ничего не появилось"
