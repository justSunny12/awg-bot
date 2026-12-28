"""Опасные средства хоста в частях и кто берёт `sqlite3`."""
from __future__ import annotations

import ast

from .paths import parsed


# ── опасные средства хоста в новых модулях ──────────────────────────────────
#
# Для всех модулей частей. Растяжка против невнимательности, как и запрет загрузки кода.

# модули, которые модулям частей не импортируются вовсе
BANNED_MODULES = frozenset({"ctypes", "pickle", "marshal", "shelve", "site", "_pickle", "_ctypes"})
# запуск процессов — только core/os/
PROCESS_MODULES = frozenset({"subprocess", "multiprocessing", "_posixsubprocess", "pty"})
_POOL = "ProcessPoolExecutor"
PROCESS_HOME = "awgbot.core.os"
_OS_PROCESS = ("system", "popen", "exec", "spawn", "posix_spawn", "fork")
_ASYNC_PROCESS = frozenset({"create_subprocess_exec", "create_subprocess_shell"})
_SYS_PATH_WRITERS = frozenset({"append", "insert", "extend", "remove", "pop", "clear", "__setitem__", "__iadd__"})


def _under(module: str, base: str) -> bool:
    return module == base or module.startswith(base + ".")


_UPGRADE42 = frozenset({"awgbot.upgrade42.source.db", "awgbot.upgrade42.move.db", "awgbot.upgrade42.target"})


def sqlite_allowed(module: str) -> bool:
    """`sqlite3` — только ядро агента, хранилище модуля агента (файл или пакет `store`), хранилище
    бота (`bot.store`): у бота своя база живого меню, в базу агента он ходит только API агента, — и программа
    переноса: чтение базы 4.2.0 (`upgrade42.source.db`), новая база (`upgrade42.move.db`) и её схема
    (`upgrade42.target`: типом соединения)."""
    bits = module.split(".")
    return (_under(module, "awgbot.agent.kernel")
            or (bits[:2] == ["awgbot", "agent"] and "store" in bits[3:])
            or _under(module, "awgbot.bot.store")
            or module in _UPGRADE42)


def _os_process(attr: str) -> bool:
    return any(attr == p or attr.startswith(p) for p in _OS_PROCESS)


def host_problems(module: str, src: str) -> list[str]:
    """«строка: что» каждого опасного средства хоста в модуле `module`:
    `from … import *`; запуск процессов вне `core/os/` (`subprocess`,
    `multiprocessing`, `pty`, `concurrent.futures.ProcessPoolExecutor`,
    `os.system|popen|exec*|spawn*|posix_spawn*|fork*`, `asyncio.create_subprocess_exec|shell`); `sqlite3` вне ядра агента и
    хранилищ; `ctypes`, `pickle`, `marshal`, `shelve`, `site`; запись в `sys.path`."""
    tree = parsed(src)
    os_names = {"os"} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.Import)
                         for a in n.names if a.name == "os" and a.asname}
    sys_names = {"sys"} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.Import)
                           for a in n.names if a.name == "sys" and a.asname}
    procs_ok = _under(module, PROCESS_HOME)
    out: list[str] = []

    def hit(node: ast.AST, what: str) -> None:
        out.append(f"{getattr(node, 'lineno', 0)}: {what}")

    def judge(node: ast.AST, name: str) -> None:
        top = name.split(".")[0]
        if top in BANNED_MODULES:
            hit(node, f"{top} — модулям частей не импортируется")
        elif top in PROCESS_MODULES and not procs_ok:
            hit(node, f"{top} — процессы запускает только core/os/")
        elif top in ("sqlite3", "_sqlite3") and not sqlite_allowed(module):
            hit(node, f"{top} — только agent/kernel, хранилище модуля агента, bot/store и базы upgrade42")

    def is_sys_path(v: ast.expr) -> bool:
        return isinstance(v, ast.Attribute) and v.attr == "path" and isinstance(v.value, ast.Name) \
            and v.value.id in sys_names

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                judge(node, a.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if any(a.name == "*" for a in node.names):
                hit(node, f"from {'.' * node.level}{mod} import * — имена только явно")
            if not node.level:
                judge(node, mod)
                for a in node.names:
                    if mod == "os" and _os_process(a.name) and not procs_ok:
                        hit(node, f"os.{a.name} — процессы запускает только core/os/")
                    if mod == "asyncio" and a.name in _ASYNC_PROCESS and not procs_ok:
                        hit(node, f"asyncio.{a.name} — процессы запускает только core/os/")
                    if a.name == _POOL and not procs_ok:
                        hit(node, f"{_POOL} — процессы запускает только core/os/")
                    if mod == "sys" and a.name == "path":
                        hit(node, "sys.path — путь импорта не правится")
        elif isinstance(node, ast.Attribute) and not procs_ok:
            if isinstance(node.value, ast.Name) and node.value.id in os_names and _os_process(node.attr):
                hit(node, f"os.{node.attr} — процессы запускает только core/os/")
            elif node.attr in _ASYNC_PROCESS or node.attr == _POOL:
                hit(node, f"{node.attr} — процессы запускает только core/os/")
        if isinstance(node, ast.Attribute) and is_sys_path(node.value) and node.attr in _SYS_PATH_WRITERS:
            hit(node, f"sys.path.{node.attr} — путь импорта не правится")
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if is_sys_path(t) or (isinstance(t, ast.Subscript) and is_sys_path(t.value)):
                    hit(node, "запись в sys.path — путь импорта не правится")
    return out


# ── SQLite во всём коде ─────────────────────────────────────────────────────

_SQLITE = ("sqlite3", "_sqlite3")


def sqlite_use(src: str) -> tuple[list[int], list[int]]:
    """(строки, где модуль берёт `sqlite3`; строки, где он сам открывает базу —
    `sqlite3.connect` под любым псевдонимом, `from sqlite3 import connect`,
    `sqlite3.Connection(...)`)."""
    tree = parsed(src)
    takes: list[int] = []
    opens: list[int] = []
    names: set[str] = set()
    openers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in _SQLITE:
                    takes.append(node.lineno)
                    names.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and not node.level and (node.module or "").split(".")[0] in _SQLITE:
            takes.append(node.lineno)
            for a in node.names:
                if a.name in ("connect", "Connection"):
                    opens.append(node.lineno)
                    openers.add(a.asname or a.name)
                elif a.name == "dbapi2":
                    names.add(a.asname or a.name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in names:
            if node.attr == "connect":
                opens.append(node.lineno)
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in openers:
                opens.append(node.lineno)
            elif (isinstance(f, ast.Attribute) and f.attr == "Connection"
                  and isinstance(f.value, ast.Name) and f.value.id in names):
                opens.append(node.lineno)
    return sorted(set(takes)), sorted(set(opens))
