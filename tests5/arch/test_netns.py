"""Сторож «в чужое сетевое пространство входит и сокет к интерфейсу привязывает только служба хоста».

Вход в пространство (`setns`, `unshare`, флаг `CLONE_NEWNET`) и привязка сокета к
интерфейсу (`SO_BINDTODEVICE`, у `setsockopt` — опция 25) требуют прав. Процессу агента
под своим пользователем их не будет, поэтому сокет ему открывает служба хоста (`net.socket`)
и отдаёт дескриптором. Сторож читает исходники `awgbot/` и `tools/`: вне службы хоста — ни
одного такого обращения, в ней — только в её слое ОС (`awgbot/core/os/netns.py`). Перечня
исключений нет: новое место — переведи на `net.socket` (назначение — в его перечень).

Цена ошибки: обращение, оставшееся в процессе агента, под пользователем без прав отказывает;
где отказ ловится (`except OSError: pass`), сокет живёт без привязки или не живёт вовсе —
молча: ответчик кворума слушает со всех интерфейсов, зонд не поднимается.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOME = "awgbot/core/os/netns.py"
NAMES = frozenset({"setns", "unshare", "CLONE_NEWNET", "SO_BINDTODEVICE"})
SO_BINDTODEVICE = 25


def _hits(tree: ast.AST) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in NAMES:
            found.append(node.attr)
        elif isinstance(node, ast.Name) and node.id in NAMES:
            found.append(node.id)
        elif isinstance(node, ast.ImportFrom):
            found += [a.name for a in node.names if a.name in NAMES]
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
            args = node.args
            if name == "getattr" and len(args) >= 2 and isinstance(args[1], ast.Constant) and args[1].value in NAMES:
                found.append(f"getattr {args[1].value}")
            elif name == "setsockopt" and len(args) >= 2 and isinstance(args[1], ast.Constant) \
                    and args[1].value == SO_BINDTODEVICE:
                found.append("setsockopt 25")
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and node.slice.value in NAMES:
            found.append(f"[{node.slice.value}]")
    return found


def _scan() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    files = sorted((ROOT / "awgbot").rglob("*.py")) + sorted((ROOT / "tools").rglob("*.py"))
    for path in files:
        if "__pycache__" in path.parts:
            continue
        hits = _hits(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if hits:
            out[path.relative_to(ROOT).as_posix()] = sorted(set(hits))
    return out


def test_only_the_os_layer_of_the_host_service_enters_spaces_and_binds_to_interfaces():
    found = _scan()
    extra = {f: h for f, h in found.items() if f != HOME}
    assert not extra, ("вход в сетевое пространство и привязка к интерфейсу — только у службы хоста "
                       f"({HOME}); процессу — сокет от неё (net.socket):\n"
                       + "\n".join(f"  {f}: {', '.join(h)}" for f, h in extra.items()))
    assert HOME in found, f"{HOME} больше не входит в пространства — сторожу пора назвать новый дом"


@pytest.mark.parametrize("code, hit", [
    ("import os\nos.setns(3, 0x40000000)\n", "setns"),
    ("from os import setns\n", "setns"),
    ("import os\nf = getattr(os, 'setns', None)\n", "getattr setns"),
    ("import os\nos.unshare(os.CLONE_NEWNET)\n", "unshare"),
    ("import os\nf = os.__dict__['setns']\n", "[setns]"),
    ("import socket\ns.setsockopt(socket.SOL_SOCKET, 25, b'awg0\\x00')\n", "setsockopt 25"),
    ("import socket\ns.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b'x')\n", "SO_BINDTODEVICE"),
    ("from socket import SO_BINDTODEVICE\n", "SO_BINDTODEVICE"),
])
def test_the_scan_sees_every_way_to_enter_or_bind(code, hit):
    assert hit in _hits(ast.parse(code)), code


def test_the_scan_does_not_take_words_or_other_options_for_hits():
    code = ('"""setns и SO_BINDTODEVICE — только слова в описании."""\n'
            "import socket\n# setns — в комментарии\nname = 'setns'\n"
            "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\nx = {'setns': 1}\n")
    assert _hits(ast.parse(code)) == []


def test_the_walk_sees_the_whole_code():
    """Сторож не зелёный по пустоте: обход видит `awgbot/` и `tools/`, а дом службы хоста в нём найден."""
    files = sorted((ROOT / "awgbot").rglob("*.py")) + sorted((ROOT / "tools").rglob("*.py"))
    assert len(files) >= 1000, f"обход видит {len(files)} файлов"
    assert HOME in _scan()
