"""Сторож опасных средств хоста в модулях частей.

В модулях частей нет: `from … import *`; запуска процессов вне `core/os/`
(`subprocess`, `multiprocessing`, `os.system|popen|exec*|spawn*|posix_spawn*|fork*`,
`asyncio.create_subprocess_exec|shell`, `pty`, `concurrent.futures.ProcessPoolExecutor`);
`sqlite3` вне ядра агента и хранилища модуля агента; `ctypes`, `pickle`, `marshal`,
`shelve`, `site`; записи в `sys.path`. Что берёт средство сегодня — `host_means.txt`
рядом («файл: средство»), перечень закрыт в обе стороны и только убывает.

Цена ошибки: процесс, запущенный не из core/os, обходит единственное место, где
проверяются аргументы и права; база вне хранилищ — второй владелец данных;
pickle и ctypes исполняют чужое; правка sys.path подменяет импорт; `import *`
прячет, откуда имя, — и правило направления его не видит.
"""
from __future__ import annotations

import functools
from pathlib import Path

import pytest

from tests5.kit.arch import PKG, ROOT, RULES, closed_list_problems, host_problems, module_name, part_of

LIST = ROOT / "tests5" / "arch" / "host_means.txt"
CEILING = 1                                             # строк перечня


def _in_parts() -> list[Path]:
    return [p for p in sorted(PKG.rglob("*.py")) if "__pycache__" not in p.parts and part_of(module_name(p)) in RULES]


def _means(rel: str, hits: list[str]) -> set[str]:
    """«файл: средство» — первое слово попадания после номера строки."""
    return {f"{rel}: {h.split(': ', 1)[1].split(' — ')[0].split(' ')[0]}" for h in hits}


@functools.cache
def _found() -> tuple[set[str], list[str]]:
    """Средства хоста по дереву — один обход на процесс прогона (спрашивают две проверки, ответ только читают). Пустой
    обход — провал здесь."""
    lines: set[str] = set()
    detail: list[str] = []
    files = _in_parts()
    assert files, "обход не видит ни одного файла частей — сторож смотрит не туда"
    for p in files:
        rel = p.relative_to(ROOT).as_posix()
        hits = host_problems(module_name(p), p.read_text(encoding="utf-8"))
        lines |= _means(rel, hits)
        detail += [f"{rel}:{h}" for h in hits]
    return lines, detail


def test_parts_use_no_dangerous_host_means_beyond_the_list():
    found, detail = _found()
    grown, _ = closed_list_problems(found, LIST, CEILING)
    assert not grown, "опасное средство хоста в модуле части:\n" + grown + "\nвсе попадания:\n" + "\n".join(detail)


def test_the_list_holds_no_means_no_longer_taken():
    """Строка перечня, которой средство уже не нужно, — готовое разрешение следующему."""
    _, gone = closed_list_problems(_found()[0], LIST, CEILING)
    assert not gone, gone


@pytest.mark.parametrize("module, line", [
    ("awgbot.agent.zzdev.jobs", "from awgbot.agent.zzdev.api import *"),
    ("awgbot.proto.zz", "from .codec import *"),
    ("awgbot.render.zz", "from os.path import *"),
    ("awgbot.agent.zzdev.jobs", "import subprocess"),
    ("awgbot.agent.zzdev.jobs", "from subprocess import run"),
    ("awgbot.core.zzfw", "import subprocess as sp"),
    ("awgbot.core.zzfw", "import multiprocessing.pool"),
    ("awgbot.agent.zzdev.jobs", "import os\nos.system('x')"),
    ("awgbot.agent.zzdev.jobs", "import os as o\no.execv('/bin/x', ['x'])"),
    ("awgbot.agent.zzdev.jobs", "os.spawnlp(os.P_WAIT, 'x')"),
    ("awgbot.agent.zzdev.jobs", "os.posix_spawnp('x', ['x'], {})"),
    ("awgbot.agent.zzdev.jobs", "os.fork()"),
    ("awgbot.agent.zzdev.jobs", "os.forkpty()"),
    ("awgbot.agent.zzdev.jobs", "os.popen('x')"),
    ("awgbot.agent.zzdev.jobs", "from os import execvp"),
    ("awgbot.render.zz", "await asyncio.create_subprocess_exec('x')"),
    ("awgbot.render.zz", "await loop.create_subprocess_shell('x')"),
    ("awgbot.render.zz", "from asyncio import create_subprocess_exec"),
    ("awgbot.agent.zzdev.jobs", "from concurrent.futures import ProcessPoolExecutor"),
    ("awgbot.agent.zzdev.jobs", "import concurrent.futures\nconcurrent.futures.ProcessPoolExecutor()"),
    ("awgbot.agent.zzdev.jobs", "from concurrent import futures\nfutures.ProcessPoolExecutor(2)"),
    ("awgbot.agent.zzdev.jobs", "import pty"),
    ("awgbot.agent.zzdev.jobs", "from pty import spawn"),
    ("awgbot.agent.zzdev.jobs", "import sqlite3"),
    ("awgbot.agent.zzdev.api", "from sqlite3 import connect"),
    ("awgbot.render.zz", "import sqlite3"),
    ("awgbot.core.zzfw", "import sqlite3"),
    ("awgbot.agent.zzstorex", "import sqlite3"),
    ("awgbot.common.zz", "import ctypes"),
    ("awgbot.proto.zz", "import pickle"),
    ("awgbot.proto.zz", "from pickle import loads"),
    ("awgbot.proto.zz", "import marshal"),
    ("awgbot.agent.zzdev.store", "import shelve"),
    ("awgbot.core.os.run", "import site"),
    ("awgbot.agent.zzdev.jobs", "import sys\nsys.path.append('/x')"),
    ("awgbot.agent.zzdev.jobs", "sys.path.insert(0, '/x')"),
    ("awgbot.agent.zzdev.jobs", "sys.path.extend(['/x'])"),
    ("awgbot.agent.zzdev.jobs", "sys.path = ['/x']"),
    ("awgbot.agent.zzdev.jobs", "sys.path += ['/x']"),
    ("awgbot.agent.zzdev.jobs", "sys.path[0] = '/x'"),
    ("awgbot.agent.zzdev.jobs", "import sys as s\ns.path.insert(0, '/x')"),
    ("awgbot.agent.zzdev.jobs", "from sys import path"),
])
def test_the_host_scan_catches_each_means(module, line):
    """Сторож сторожа: каждое средство ловится вне своего места."""
    assert host_problems(module, line + "\n"), (module, line)


@pytest.mark.parametrize("module, line", [
    ("awgbot.core.os", "import subprocess\nsubprocess.run(['x'])"),
    ("awgbot.core.os.run", "import os\nos.execv('/bin/x', ['x'])"),
    ("awgbot.core.os.spawn", "await asyncio.create_subprocess_exec('x')"),
    ("awgbot.core.os.pool", "from concurrent.futures import ProcessPoolExecutor\nimport pty"),
    ("awgbot.agent.zzdev.jobs", "from concurrent.futures import ThreadPoolExecutor"),
    ("awgbot.agent.kernel.db", "import sqlite3"),
    ("awgbot.agent.kernel", "import sqlite3"),
    ("awgbot.agent.zzdev.store", "import sqlite3"),
    ("awgbot.agent.zzdev.store.rows", "import sqlite3"),
    ("awgbot.agent.zzres.zzquo.store", "import sqlite3"),
    ("awgbot.agent.zzdev.jobs", "import os\nos.environ.get('X')\nos.path.join('a', 'b')"),
    ("awgbot.agent.zzdev.jobs", "import sys\nprint(sys.path[0])"),
    ("awgbot.agent.zzdev.jobs", "from awgbot.agent.zzdev.api import Api"),
    ("awgbot.agent.zzdev.jobs", "self.fork = 1\nx.system"),
])
def test_the_host_scan_spares_the_places_that_own_the_means(module, line):
    """Процессы — в core/os, база — в ядре агента и хранилищах; обычное чтение `sys.path`,
    `os.path`, `os.environ` и чужие атрибуты с похожими именами — не попадание."""
    assert host_problems(module, line + "\n") == [], (module, line, host_problems(module, line + "\n"))


def test_the_host_scan_has_modules_to_check():
    """Сторож не зелёный по пустоте: модулей частей много, и средство, вписанное в один из
    них, ловится."""
    files = _in_parts()
    assert len(files) >= 790, f"обход видит {len(files)} файлов частей"
    sample = next(p for p in files if module_name(p).startswith("awgbot.proto."))
    src = sample.read_text(encoding="utf-8") + "\nimport subprocess\n"
    assert host_problems(module_name(sample), src)
