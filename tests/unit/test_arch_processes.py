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
    # гостевой экземпляр живёт в зоне резерва и к службе хоста не ходит: команды в своём пространстве
    # он зовёт сам — до гостевого агента
    "awgbot/infra/awg/__init__.py": "гостевой экземпляр: имя модуля процессов для подмен пакета",
    "awgbot/infra/awg/seam.py": "гостевой экземпляр: единый вход команд пакета awg в зоне",
    "awgbot/infra/awg/iface_zone.py": "гостевой экземпляр: интерфейсы в зоне",
    "awgbot/infra/routing/base.py": "гостевой экземпляр: команды слоя маршрутизации в зоне",
    "awgbot/infra/routing/feeds.py": "гостевой экземпляр: конфиг и перезапуск резолвера зоны",
    "awgbot/util/netns.py": "вход в сетевое пространство программой — стенду и его тестам",
    # процесс открытия резерва: песочница временного юнита и труба с секретами — до операции зоны
    "awgbot/domain/services/reserve/openproc.py": "запуск и остановка процесса открытия резерва",
    "awgbot/infra/rsvproc/guestconf.py": "сертификат вебхука гостя — в самом процессе открытия",
    # запуск самого себя вне своей контрольной группы
    "awgbot/infra/detach.py": "восстановление из резервной копии останавливает и подменяет сам сервис",
    "awgbot/infra/systemd.py": "юниты вне реестра службы хоста (свой сервис, awg-quick@) — проверка на старте",
    "awgbot/domain/selfupdate/marks.py": "проверка «есть ли на что откатиться» — уходит с группой update",
    # команды терминала от root и инструменты выпуска
    "tools/firewall.py": "команда терминала: постановка пакета nftables и выключение ufw по слову человека",
    "tools/join.py": "команда терминала: перезапуск агента после подключения — уходит с группой update",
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
