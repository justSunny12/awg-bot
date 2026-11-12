"""seam.py — часть пакета awg (см. __init__): файлы сервера — кодом, без
программ, и слова отказов команд гостевого экземпляра.

Программы гость запускает исполнителем зоны (`infra/zonexec.py`) прямо из
модулей, где составляется команда (`iface_zone.py`, `peers.py`, `params.py`,
`server.py`, `blocks_zone.py`); здесь — как их отказ звучит в слое awg
(`ZONE`: прежние слова `AwgError`). На хосте программы запускает служба хоста,
а файлы хоста читаются тем же кодом (`read_local`)."""
from __future__ import annotations

import os
import stat

from awgbot.infra import zonexec

from .common import AwgError

# Отказ команды зоны — прежними словами слоя: программы нет, срок вышел, код не 0
ZONE = zonexec.Errors(
    missing=lambda args, e: AwgError(f"Команда не найдена: {args[0]} ({e})"),
    timeout=lambda args: AwgError(f"Таймаут команды: {' '.join(args[:4])}..."),
    failed=lambda args, err: AwgError(f"Ошибка команды {' '.join(args[:5])}: {err}"),
)


# ─────────────────────────────────────────────────────────────────────────────
# Чтение / запись файлов сервера
# ─────────────────────────────────────────────────────────────────────────────

def read_file(path: str) -> str:
    """Файл зоны гостя (конфиг клона, общий ключ) — чтением, без программы.
    Не прочитался — `AwgError`."""
    return read_local(path)


def read_local(path: str) -> str:
    """Файл хоста — чтением, без запуска программы: конфиг интерфейса и общий
    ключ для резервной копии, пакета резерва и конфигов устройств. Не
    прочитался — `AwgError`."""
    try:
        with open(path, "rb") as src:
            return src.read().decode(errors="replace")
    except OSError as e:
        raise AwgError(f"Файл не читается: {path} ({e.strerror or type(e).__name__})") from None


def write_file(path: str, content: str) -> None:
    """Пишет файл целиком: усечение и запись в тот же файл — inode и права
    прежние, нового файла — по маске процесса (как прежде `cat > файл`).
    Не записался — `AwgError`."""
    try:
        with open(path, "wb") as dst:
            dst.write(content.encode())
    except OSError as e:
        raise AwgError(f"Файл не записан: {path} ({e.strerror or type(e).__name__})") from None


def copy_file(src: str, dst: str) -> None:
    """Копия файла как у `cp` без ключей: в существующий — усечением, inode и
    права его прежние; нового — с правами источника под маской процесса (копия
    конфига с закрытым ключом не становится читаемой всем). Не вышло — `AwgError`."""
    try:
        with open(src, "rb") as f:
            data = f.read()
            mode = stat.S_IMODE(os.fstat(f.fileno()).st_mode)
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
    except OSError as e:
        raise AwgError(f"Файл не скопирован: {src} в {dst} ({e.strerror or type(e).__name__})") from None
