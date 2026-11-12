"""
Общее для тестов копий 4.2.0: резервные копии наборов `tests/fixtures/db420/*/backup/`
(сняты кодом тега, argon2id с боевыми параметрами), их расшифровка фразой из README
фикстур, распаковка во временный каталог и сверка баз по таблицам и строкам.
"""
from __future__ import annotations

import contextlib
import functools
import io
import json
import re
import sqlite3
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "db420"
SETS = sorted(p.parent.parent.name for p in FIX.glob("*/backup/*.tgz.enc"))
MOMENT = datetime(2026, 11, 12, 10, 0, 0)


def phrase() -> str:
    found = re.search(r"Фраза шифрования копий: `([^`]+)`", (FIX / "README.md").read_text(encoding="utf-8"))
    assert found is not None
    return found.group(1)


@contextlib.contextmanager
def _fighting_params() -> Iterator[None]:
    """Копия снята боевыми параметрами argon2id, а тесты держат их облегчёнными."""
    from nacl import pwhash
    from awgbot.util import secrets_util
    was = secrets_util._OPS, secrets_util._MEM
    secrets_util._OPS, secrets_util._MEM = pwhash.argon2id.OPSLIMIT_MODERATE, pwhash.argon2id.MEMLIMIT_MODERATE
    try:
        yield
    finally:
        secrets_util._OPS, secrets_util._MEM = was


def blob(name: str) -> bytes:
    return next((FIX / name / "backup").glob("*.tgz.enc")).read_bytes()


@functools.lru_cache(maxsize=None)
def plain(name: str) -> bytes:
    """Расшифрованный архив копии набора (один раз на процесс: расшифровка — секунды)."""
    from awgbot.util import secrets_util
    with _fighting_params():
        return secrets_util.decrypt(blob(name), passphrase=phrase())


def member(name: str, path: str) -> bytes:
    with tarfile.open(fileobj=io.BytesIO(plain(name)), mode="r:*") as tar:
        f = tar.extractfile(path)
        assert f is not None, path
        return f.read()


def label(name: str) -> dict:
    return json.loads(member(name, "state/backup-meta.json"))


def env_admin(name: str) -> int:
    from awgbot.domain.backup import meta
    return int(meta.env_admin_id(member(name, "state/env")))


def unpack(name: str, dest: Path) -> Path:
    """Распакованная копия — как её видит `awg-bot restore` в своём временном каталоге."""
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(plain(name)), mode="r:*") as tar:
        tar.extractall(dest, filter="data")
    return dest


def base_of(copy: Path) -> Path:
    return copy / "state" / "bot.db"


def head(path: Path) -> tuple[int, int]:
    raw = path.read_bytes()[:100]
    return int.from_bytes(raw[60:64], "big"), int.from_bytes(raw[68:72], "big")


def frozen(monkeypatch) -> None:
    """Время шага — одно для двух прогонов: моменты записей шага сравнимы байт в байт."""
    from awgbot.agent.kernel.steps.s001 import identity, state

    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):                          # noqa: ANN001 — как у datetime
            return MOMENT.replace(tzinfo=tz)

    for mod in (identity, state):
        monkeypatch.setattr(mod, "datetime", _Frozen)


def dump(path: Path) -> dict[str, object]:
    """База целиком: схема (операторы из sqlite_master по имени), строки каждой таблицы
    множеством по именам столбцов, номер и редакция схемы."""
    con = sqlite3.connect(str(path))
    try:
        out: dict[str, object] = {
            "schema": sorted((r[0], r[1], r[2]) for r in con.execute(
                "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")),
            "head": (con.execute("PRAGMA user_version").fetchone()[0], con.execute("PRAGMA application_id").fetchone()[0]),
        }
        for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
            cols = sorted(r[1] for r in con.execute(f'PRAGMA table_info("{table}")'))
            names = ", ".join(f'"{c}"' for c in cols)
            out[table] = (cols, sorted(repr(tuple(r)) for r in con.execute(f'SELECT {names} FROM "{table}"')))
        return out
    finally:
        con.close()
