"""Сторож «процессы запускает только служба хоста» — по прежнему слою и командам терминала.

Части `core`/`agent`/`bot` стережёт общий сторож границ (`tests/archkit.py`:
запуск процессов — только `awgbot/core/os/`). Прежний слой (`infra`, `domain`,
`runtime`, `util`, обработчики бота) и `tools/` он не смотрит — здесь они: любой
модуль, который берёт `subprocess` (или иной способ запустить программу),
обязан стоять в перечне `ALLOWED` с причиной. Перечень закрытый в обе стороны:
новый модуль с процессом — провал; модуль из перечня, переставший запускать
процессы, — тоже провал (строку пора снять: перечень обязан сужаться).
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PROCESS_MODULES = frozenset({"subprocess", "multiprocessing", "_posixsubprocess", "pty"})
_OS_CALLS = frozenset({"system", "popen", "posix_spawn", "posix_spawnp", "fork", "forkpty",
                       "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe",
                       "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe"})
_ASYNC = frozenset({"create_subprocess_exec", "create_subprocess_shell", "subprocess_exec", "subprocess_shell"})

# модуль → почему ему пока можно запускать процессы самому
ALLOWED: dict[str, str] = {
    # гостевой экземпляр живёт в зоне резерва и к службе хоста не ходит: его команды в своём
    # пространстве — один исполнитель с закрытым перечнем программ (кто его зовёт — ZONE_CALLERS ниже)
    "awgbot/infra/zonexec.py": "команды гостевого экземпляра в его зоне — граница, не долг",
    "awgbot/infra/systemd.py": "гостевой экземпляр: автозагрузка юнитов на старте",
    # команды терминала от root и инструменты выпуска
    "tools/firewall.py": "команда терминала: постановка пакета nftables и выключение ufw по слову человека",
    "tools/release_sign.py": "инструмент выпуска (в поставку не идёт): связка ключей сборщика",
}


def _launches(tree: ast.AST) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name.split(".")[0] in PROCESS_MODULES]
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if top in PROCESS_MODULES:
                found.append(node.module or "")
            elif top == "os":
                found += [f"os.{a.name}" for a in node.names if a.name in _OS_CALLS]
            elif top == "asyncio":
                found += [f"asyncio.{a.name}" for a in node.names if a.name in _ASYNC]
        elif isinstance(node, ast.Attribute):
            base = node.value.id if isinstance(node.value, ast.Name) else ""
            if base == "os" and node.attr in _OS_CALLS:
                found.append(f"os.{node.attr}")
            elif node.attr in _ASYNC:
                found.append(node.attr)
            elif node.attr == "subprocess" and base in ("pkg", "sp"):      # псевдоним пакета: `pkg.subprocess.run`
                found.append(f"{base}.subprocess")
    return found


def _scan() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    files = [p for p in (ROOT / "awgbot").rglob("*.py") if "core" not in p.relative_to(ROOT / "awgbot").parts[:1]]
    files += list((ROOT / "tools").rglob("*.py"))
    for path in sorted(files):
        hits = _launches(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if hits:
            out[path.relative_to(ROOT).as_posix()] = sorted(set(hits))
    return out


def test_only_listed_modules_outside_the_host_service_launch_processes():
    found = _scan()
    extra = {f: hits for f, hits in found.items() if f not in ALLOWED}
    assert not extra, ("процессы запускает только служба хоста — переведи на её операцию "
                       "(или внеси в перечень с причиной, если это законное исключение):\n"
                       + "\n".join(f"  {f}: {', '.join(h)}" for f, h in extra.items()))


def test_the_list_of_exceptions_only_shrinks():
    found = _scan()
    stale = sorted(f for f in ALLOWED if f not in found)
    assert not stale, "модуль процессов больше не запускает — сними строку из перечня:\n  " + "\n  ".join(stale)


@pytest.mark.parametrize("code, hit", [
    ("import subprocess\n", "subprocess"),
    ("from subprocess import run\n", "subprocess"),
    ("import multiprocessing as mp\n", "multiprocessing"),
    ("import os\nos.system('true')\n", "os.system"),
    ("import os\nos.execv('/bin/true', ['true'])\n", "os.execv"),
    ("from os import popen\n", "os.popen"),
    ("import asyncio\nasync def f():\n    await asyncio.create_subprocess_exec('true')\n", "create_subprocess_exec"),
    ("async def f(loop):\n    await loop.subprocess_exec(None, 'true')\n", "subprocess_exec"),
    ("from awgbot.infra import awg as pkg\npkg.subprocess.run(['true'])\n", "pkg.subprocess"),
    ("import pty\n", "pty"),
])
def test_the_scan_sees_every_way_to_launch_a_program(code, hit):
    assert hit in _launches(ast.parse(code)), code


def test_the_scan_does_not_take_words_for_launches():
    code = "import os\n# subprocess — только слово в комментарии\nname = 'subprocess'\nos.path.exists('/x')\nos.execution = 1\n"
    assert _launches(ast.parse(code)) == []


# ── исполнитель команд зоны гостевого экземпляра ────────────────────────────
# Запускать программы зоны можно только из модуля, где составляется команда, и только этих:
# вызывающий через посредника снова спрятал бы запуск от сторожа. Новый вызывающий — правка перечня.
ZONEXEC = "awgbot.infra.zonexec"
ZONE_FUNCS = frozenset({"run", "_spawn"})
ZONE_CALLERS: dict[str, str] = {
    "awgbot/infra/awg/iface_zone.py": "интерфейс клона: состояние, второй адрес",
    "awgbot/infra/awg/peers.py": "применение конфига клона (strip и syncconf)",
    "awgbot/infra/awg/params.py": "открытый ключ из закрытого",
    "awgbot/infra/awg/server.py": "перезапуск клона: вниз, setconf, вверх",
    "awgbot/infra/awg/blocks_zone.py": "блокировки зоны и снятие прежних правил",
    "awgbot/infra/routing/inzone.py": "транзит, политика, адреса в туннеле, зонды и факты",
    "awgbot/infra/routing/feeds.py": "проверка конфига списков резолвера зоны",
}


def _zone_calls(tree: ast.AST) -> list[str]:
    """Обращения к функциям исполнителя зоны: через имя модуля (под любым псевдонимом),
    полным путём и прямым импортом имени."""
    names: set[str] = set()
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == ZONEXEC:
                found += [f"from-import {a.name}" for a in node.names if a.name in ZONE_FUNCS or a.name == "*"]
            elif node.module == "awgbot.infra":
                names |= {a.asname or a.name for a in node.names if a.name == "zonexec"}
        elif isinstance(node, ast.Import):
            names |= {a.asname for a in node.names if a.name == ZONEXEC and a.asname}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ZONE_FUNCS:
            base = node.value
            if isinstance(base, ast.Name) and base.id in names:
                found.append(f"{base.id}.{node.attr}")
            elif ast.unparse(base) == ZONEXEC:
                found.append(f"{ZONEXEC}.{node.attr}")
    return found


def _zone_scan() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for path in sorted((ROOT / "awgbot").rglob("*.py")) + sorted((ROOT / "tools").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel == "awgbot/infra/zonexec.py":
            continue
        hits = _zone_calls(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if hits:
            out[rel] = sorted(set(hits))
    return out


def test_only_listed_modules_run_programs_of_the_guest_zone():
    extra = {f: h for f, h in _zone_scan().items() if f not in ZONE_CALLERS}
    assert not extra, ("программы зоны гостя зовёт модуль вне перечня — составляй команду там, где она "
                       "нужна, и впиши модуль с причиной:\n"
                       + "\n".join(f"  {f}: {', '.join(h)}" for f, h in extra.items()))


def test_the_list_of_zone_callers_only_shrinks():
    stale = sorted(f for f in ZONE_CALLERS if f not in _zone_scan())
    assert not stale, "модуль программ зоны больше не зовёт — сними строку:\n  " + "\n  ".join(stale)


@pytest.mark.parametrize("code, hit", [
    ("from awgbot.infra import zonexec\nzonexec.run(['ip'], timeout=1)\n", "zonexec.run"),
    ("from awgbot.infra import zonexec as zx\nzx.run(['ip'], timeout=1)\n", "zx.run"),
    ("from awgbot.infra.zonexec import run\n", "from-import run"),
    ("from awgbot.infra.zonexec import *\n", "from-import *"),
    ("import awgbot.infra.zonexec\nawgbot.infra.zonexec.run(['ip'], timeout=1)\n", "awgbot.infra.zonexec.run"),
    ("import awgbot.infra.zonexec as zx\nzx._spawn(['ip'], input=None, timeout=1)\n", "zx._spawn"),
])
def test_the_zone_scan_sees_every_way_to_reach_the_executor(code, hit):
    assert hit in _zone_calls(ast.parse(code)), code


def test_the_zone_scan_does_not_take_neighbours_for_calls():
    code = ("from awgbot.infra import zonexec\nx = zonexec.Timeout\ne = zonexec.Errors\n"
            "class C:\n    def run(self):\n        return self.run()\n")
    assert _zone_calls(ast.parse(code)) == []


def test_the_guard_catches_a_caller_off_the_list_and_a_line_without_a_call(monkeypatch):
    """Сторож в обе стороны: модуль, зовущий исполнитель мимо перечня, и строка
    перечня без вызова — провалы."""
    found = _zone_scan()
    monkeypatch.setitem(ZONE_CALLERS, "awgbot/infra/zz_not_a_caller.py", "проба")
    with pytest.raises(AssertionError, match="zz_not_a_caller"):
        test_the_list_of_zone_callers_only_shrinks()
    monkeypatch.delitem(ZONE_CALLERS, "awgbot/infra/zz_not_a_caller.py")
    first = next(iter(found))
    monkeypatch.delitem(ZONE_CALLERS, first)
    with pytest.raises(AssertionError, match=first):
        test_only_listed_modules_run_programs_of_the_guest_zone()


def test_the_process_module_is_not_handed_out_by_the_guest_layers():
    """Имя модуля процессов наружу слоёв гостя не отдаётся: подмены идут на исполнитель зоны."""
    from awgbot.infra import awg
    from awgbot.infra.routing import base, feeds, inzone
    for mod in (awg, base, feeds, inzone):
        assert not hasattr(mod, "subprocess"), mod.__name__
    assert "subprocess" not in awg.__all__
