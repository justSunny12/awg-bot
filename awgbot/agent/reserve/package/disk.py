"""disk.py — файлы подпакета в каталоге данных агента: атомарная запись и снимки слияния возврата.

Снимок слияния (`reserve/out/base-<поколение>.db`, 0600, каталог 0700) — реплика, с которой стартует гость основы при
переезде без журнала: отправленная реплика пакета (кладётся при сборке) или финальная реплика передачи. По нему
слияние возврата отличает удалённое на втором сервере от нового; без него слияние идёт без удалений. Нужен ровно в
сценарии «основа умерла», поэтому пишется атомарно: после краха на диске прежний файл или новый целиком, а не
усечённый. Какие поколения хранить, решает подтверждение (`sender`).
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Collection, Final

log = logging.getLogger("awgbot.agent.reserve.package")

OUT: Final = ("reserve", "out")
_BASE: Final = re.compile(r"base-([0-9]+)\.db")


def write_atomic(path: Path, data: bytes) -> None:
    """Файл целиком или прежний: временный рядом (0600), fsync, подмена, fsync каталога; каталог — 0700."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    dfd = os.open(str(path.parent), os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


class Bases:
    """Снимки слияния возврата по поколениям пакета."""

    def __init__(self, data_dir: str) -> None:
        self._dir: Final = Path(data_dir).joinpath(*OUT)

    def _path(self, gen: int) -> Path:
        return self._dir / f"base-{int(gen)}.db"

    def put(self, gen: int, db: bytes) -> None:
        """Снимок поколения `gen` — на диск (прежний того же поколения заменяется). Не лёг — `OSError` наружу."""
        write_atomic(self._path(gen), db)

    def get(self, gen: int) -> str | None:
        p = self._path(gen)
        return str(p) if gen > 0 and p.is_file() else None

    def keep(self, gens: Collection[int]) -> None:
        """Снимки всех поколений, кроме `gens`, — прочь (недоснятый файл — строка журнала, снимется следующим)."""
        try:
            names = os.listdir(self._dir)
        except OSError:
            return
        for name in names:
            got = _BASE.fullmatch(name)
            if got is None or int(got.group(1)) in gens:
                continue
            try:
                os.unlink(self._dir / name)
            except OSError as e:
                log.info("резерв: снимок слияния %s не снят: %s", name, type(e).__name__)


__all__ = ["Bases", "OUT", "write_atomic"]
