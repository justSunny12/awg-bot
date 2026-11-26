"""Сборщик фикстур установок 4.2.0 (tests5/fixtures/db420/<набор>/).

Запуск руками из корня репозитория:

    .venv/bin/python tests5/fixtures/db420/build.py

Что делает:
  1. `git archive v4.2.0` во временный каталог — дерево тега целиком, с его
     tests/ (conftest, помощники пары, шлюзов и стенда);
  2. кладёт scenario_420.py в tests/integration/ этого дерева и запускает на нём
     pytest тега отдельным интерпретатором (PYTHONPATH — дерево тега, окружение
     чистое: ни /etc/awg-bot, ни conf/ и data/ рабочего дерева в него не попадают);
     сценарий снимает наборы во временный каталог: bot.db, conf/, env, backup/;
  3. превращает каждый набор в хранимый вид: база — текстовым дампом base.sql
     (sqlite3 iterdump; у большой базы — base.sql.gz), conf/, env, копии в backup/
     как есть, manifest.json — счётчики, по которым тест миграции сверит «каждая
     строка учтена»;
  4. заменяет каталоги наборов здесь целиком.

Пересборка меняет всё (ключи устройств, время, соли копий) — фикстура снимается
один раз и хранится; тест (tests/unit/test_db420_fixtures.py) её не пересобирает.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TAG = "v4.2.0"
# Фраза шифрования копий (README набора); заглушки — вида, принятого в тестах проекта
PHRASE = "DUMMY db420 fixture phrase"
BOT_TOKEN = "123456789:AA-DUMMY"
ADMIN_ID = "100000001"
SETS = ("clean", "users", "pair_two_admins", "pair_one_admin", "gateways", "big", "gateway_host")
GZIP_SETS = ("big",)                 # дамп больше 30 МБ — сжатым: текст доменов жмётся в десятки раз


def _git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True).stdout


def unpack(dst: Path) -> str:
    """Дерево тега в dst; возвращает коммит тега."""
    commit = _git("rev-parse", f"{TAG}^{{commit}}").decode().strip()
    subprocess.run(["tar", "-x", "-C", str(dst)], input=_git("archive", TAG), check=True)
    return commit


def run_scenario(tree: Path, out: Path) -> None:
    shutil.copy2(HERE / "scenario_420.py", tree / "tests" / "integration" / "test_db420_scenario.py")
    env = {"HOME": os.environ.get("HOME", "/tmp"), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
           "TMPDIR": os.environ.get("TMPDIR", "/tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": str(tree), "PYTHONDONTWRITEBYTECODE": "1",
           "DB420_OUT": str(out), "DB420_PHRASE": PHRASE, "BOT_TOKEN": BOT_TOKEN, "ADMIN_ID": ADMIN_ID}
    r = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-n", "0", "-q", "-x",
                        "tests/integration/test_db420_scenario.py"], cwd=tree, env=env)
    if r.returncode != 0:
        sys.exit(f"сценарий тега не прошёл (код {r.returncode}) — наборы не тронуты")


def _role(conf: Path) -> str:
    text = (conf / "app.yaml").read_text(encoding="utf-8")
    m = re.search(r'^role:\s*"?([a-z]+)"?', text, flags=re.M)
    return m.group(1) if m else "client"


def manifest(con: sqlite3.Connection) -> dict:
    """Счётчики базы: то, что тест миграции сверит построчно."""
    one = lambda sql: con.execute(sql).fetchone()[0]          # noqa: E731
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    keys = [r[0] for r in con.execute("SELECT key FROM server_state ORDER BY key")]
    return {
        "user_version": one("PRAGMA user_version"),
        "profiles": one("SELECT COUNT(*) FROM clients WHERE is_service = 0"),
        "profiles_service": one("SELECT COUNT(*) FROM clients WHERE is_service = 1"),
        "profiles_pending": one("SELECT COUNT(*) FROM clients WHERE activation_status = 'pending'"),
        "devices": one("SELECT COUNT(*) FROM devices"),
        "tg_ids": one("SELECT COUNT(DISTINCT tg_id) FROM clients WHERE tg_id IS NOT NULL"),
        "holders": one("SELECT COUNT(*) FROM clients WHERE kind = 'guest'"),
        "held_devices": one("SELECT COUNT(*) FROM devices WHERE holder_client_id IS NOT NULL"),
        "invites": {"profile": one("SELECT COUNT(*) FROM clients WHERE invite_code IS NOT NULL"),
                    "device": one("SELECT COUNT(*) FROM device_friend WHERE friend_code IS NOT NULL")},
        "gateways": one("SELECT COUNT(*) FROM gateways"),
        "reserve_peer": one("SELECT COUNT(*) FROM reserve_peer"),
        "server_state": {"count": len(keys), "keys": keys},
        "tables": {t: one(f'SELECT COUNT(*) FROM "{t}"') for t in tables},
    }


def store(src: Path, dst: Path, *, version: str, commit: str) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    con = sqlite3.connect(str(src / "bot.db"))
    try:
        dump = "\n".join(con.iterdump()) + "\n"
        facts = manifest(con)
    finally:
        con.close()
    if dst.name in GZIP_SETS:
        with open(dst / "base.sql.gz", "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0,
                                                                    filename="base.sql") as gz:
            gz.write(dump.encode("utf-8"))
    else:
        (dst / "base.sql").write_text(dump, encoding="utf-8")
    shutil.copytree(src / "conf", dst / "conf")
    shutil.copy2(src / "env", dst / "env")
    backups = []
    if (src / "backup").is_dir():
        shutil.copytree(src / "backup", dst / "backup")
        backups = sorted(p.name for p in (dst / "backup").iterdir())
    env_keys = [ln.split("=", 1)[0] for ln in (src / "env").read_text(encoding="utf-8").splitlines() if "=" in ln]
    doc = {"set": dst.name, "version": version, "tag": TAG, "commit": commit, "role": _role(src / "conf"),
           "dump": "base.sql.gz" if dst.name in GZIP_SETS else "base.sql", "dump_lines": dump.count("\n"),
           "env_keys": env_keys, "backups": backups, **facts}
    (dst / "manifest.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="db420-") as tmp:
        tree, out = Path(tmp) / "tree", Path(tmp) / "out"
        tree.mkdir()
        out.mkdir()
        commit = unpack(tree)
        version = re.search(r'__version__\s*=\s*"([^"]+)"',
                            (tree / "awgbot" / "__version__.py").read_text(encoding="utf-8")).group(1)
        run_scenario(tree, out)
        missing = [s for s in SETS if not (out / s / "bot.db").exists()]
        if missing:
            sys.exit(f"сценарий не снял наборы: {', '.join(missing)}")
        for name in SETS:
            store(out / name, HERE / name, version=version, commit=commit)
            m = json.loads((HERE / name / "manifest.json").read_text(encoding="utf-8"))
            print(f"{name}: дамп {m['dump_lines']} строк, профилей {m['profiles']}, устройств {m['devices']}, "
                  f"ключей server_state {m['server_state']['count']}")


if __name__ == "__main__":
    main()
