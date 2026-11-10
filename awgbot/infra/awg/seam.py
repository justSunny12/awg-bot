"""seam.py — часть пакета awg (см. __init__): запуск команд (`_run`, `_exec*`),
чтение и запись файлов сервера.

Запуском программ отсюда пользуется только гостевой экземпляр в своей зоне
(`iface_zone.py`, `blocks_zone.py`, перезапуск клона): на хосте программы
запускает служба хоста, а файлы хоста читаются без программы (`read_local`)."""
from __future__ import annotations

import subprocess
from typing import Optional

from awgbot.infra import awg as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде

from .common import AwgError


# ─────────────────────────────────────────────────────────────────────────────
# Низкоуровневый запуск команд
# ─────────────────────────────────────────────────────────────────────────────

def _run(
    args: list[str],
    input_data: Optional[bytes] = None,
    timeout: int = 15,
    check: bool = True,
) -> subprocess.CompletedProcess:
    """Запускает произвольную команду (list, без shell). Возвращает CompletedProcess.
    При check=True и ненулевом коде — AwgError с stderr."""
    try:
        proc = subprocess.run(
            args,
            input=input_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except FileNotFoundError as e:
        raise AwgError(f"Команда не найдена: {args[0]} ({e})")
    except subprocess.TimeoutExpired:
        raise AwgError(f"Таймаут команды: {' '.join(args[:4])}...")
    if check and proc.returncode != 0:
        err = proc.stderr.decode(errors="replace").strip()
        raise AwgError(f"Ошибка команды {' '.join(args[:5])}: {err}")
    return proc


def _exec(args: list[str], **kw) -> subprocess.CompletedProcess:
    """Команда на сервере awg — прямо на хосте. Единственный вход: через неё
    ходят и блокировки, и правка конфига, и условная маршрутизация."""
    return pkg._run(list(args), **kw)


def _exec_i(args: list[str], input_data: bytes, **kw) -> subprocess.CompletedProcess:
    """То же с подачей stdin."""
    return pkg._run(list(args), input_data=input_data, **kw)


def _exec_sh(script: str, *args: str, **kw) -> subprocess.CompletedProcess:
    """`sh -c '<script>' sh <args…>` — для пайпов и редиректов.
    Текст сценария — постоянный; всё, что меняется (пути, имена), идёт
    аргументами и в сценарии стоит как "$1", "$2": оболочка подставляет
    значение аргумента, не разбирая его, и путь с кавычкой, `$(…)` или «;»
    остаётся путём. Подставлять значения в сам текст сценария нельзя —
    двойные кавычки от подстановки команды не защищают."""
    return pkg._exec(["sh", "-c", script, "sh", *args], **kw)


# ─────────────────────────────────────────────────────────────────────────────
# Чтение / запись файлов сервера
# ─────────────────────────────────────────────────────────────────────────────

def read_file(path: str) -> str:
    return pkg._exec(["cat", path]).stdout.decode(errors="replace")


def read_local(path: str) -> str:
    """Файл хоста — чтением, без запуска программы: конфиг интерфейса и общий
    ключ для резервной копии, пакета резерва и конфигов устройств. Не
    прочитался — `AwgError`, как прежде отказ `cat`. Гостевой путь
    (`iface_zone`) остаётся на `read_file`."""
    try:
        with open(path, "rb") as src:
            return src.read().decode(errors="replace")
    except OSError as e:
        raise AwgError(f"Файл не читается: {path} ({e.strerror or type(e).__name__})") from None


def write_file(path: str, content: str) -> None:
    """Пишет файл целиком через stdin (без heredoc → без риска инъекций).
    `cat > file` усекает существующий файл, сохраняя inode и права."""
    # Путь — аргументом сценария, а не в его тексте. Он приходит из констант
    # конфига, но конфиг — это yaml, который правят руками: в тексте сценария
    # путь с `$(…)` или кавычкой исполнился бы командой от root.
    pkg._exec_i(["sh", "-c", 'cat > "$1"', "sh", path], input_data=content.encode())
