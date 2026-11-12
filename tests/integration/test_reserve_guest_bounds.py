"""Потолки памяти, которые root ставит юнитам зоны, и ручной запуск процесса открытия —
по файлам, которые пишет гость, но не на его слово.

- база в хранилище гостя и снимок `rep.bin` на его диске считаются занятым местом
  обычного файла без следования ссылкам (каталог `data` и файл), не больше потолка
  базы: разреженный файл, ссылка вместо базы и файл больше потолка потолок памяти
  не растят; честные файлы дают прежние числа;
- открытие с огромным по `st_size` снимком запускается с ограниченным потолком, а не
  отказом формы на размере;
- процесс открытия без входа от службы хоста (руками) на смонтированном и непустом
  хранилище отказывает до любой записи; на свежем — идёт дальше.

Цена ошибки: гость разреженным файлом снимает себе потолок памяти и вытесняет хост;
процесс открытия получает потолок в терабайты или не запускается вовсе; ручной
запуск от root заполняет хранилище прежнего гостя по его ссылкам — база и настройки
резерва затёрты пакетом второй стороны.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from awgbot.common import config
from awgbot.infra import rsvzone
from awgbot.infra.rsvproc import intake
from awgbot.util.rsvpkg import seal
from tools import rsvopen

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration.test_reserve_hosting import host
from tests.integration.test_reserve_open_memory_db import _ceiling, _rep_file

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host"]
MB = 1024 * 1024


def _base(data: bytes | None = None, *, sparse: int = 0) -> Path:
    path = rsvzone.RUN_DIR / "data" / "bot.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        if data:
            f.write(data)
        if sparse:
            f.truncate(sparse)
    return path


# ── размеры из каталогов гостя ──────────────────────────────────────────────

@pytest.mark.parametrize("size", [1 * MB, 3 * MB, 30 * MB + 5])
def test_honest_files_give_the_former_numbers(size):
    _base(b"\1" * size)
    assert rsvzone.guest_db_size() == size
    rep = _rep_file(70 * MB)
    assert rsvzone.rep_sizes() == (len(rep), 70 * MB)
    assert rsvzone.guest_db_size() == 70 * MB
    assert rsvzone.guest_memory_mb(rsvzone.guest_db_size()) == rsvzone.guest_memory_mb(70 * MB)


def test_a_sparse_base_does_not_raise_the_ceiling():
    _base(b"\1" * MB, sparse=40 << 30)                   # «40 ГБ» по размеру, записан мегабайт
    assert (rsvzone.RUN_DIR / "data" / "bot.db").stat().st_size == 40 << 30
    assert rsvzone.guest_db_size() <= 2 * MB


def test_a_link_in_place_of_the_base_or_its_directory_is_not_counted(tmp_path):
    big = tmp_path / "host-db"
    big.write_bytes(b"\1" * (5 * MB))
    path = rsvzone.RUN_DIR / "data" / "bot.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(big)
    assert rsvzone.guest_db_size() == 0
    path.unlink()
    path.parent.rmdir()
    (tmp_path / "host-data").mkdir()
    (tmp_path / "host-data" / "bot.db").write_bytes(b"\1" * (5 * MB))
    path.parent.symlink_to(tmp_path / "host-data")
    assert rsvzone.guest_db_size() == 0


def test_a_base_bigger_than_the_ceiling_counts_as_the_ceiling(monkeypatch):
    monkeypatch.setattr(rsvzone, "DB_SIZE_CEIL", 2 * MB)
    _base(b"\1" * (3 * MB))
    assert rsvzone.guest_db_size() == 2 * MB


def test_a_sparse_snapshot_counts_only_what_is_written():
    rep = _rep_file(10 * MB)
    with open(rsvzone.REP_PATH, "r+b") as f:
        f.truncate(2 << 40)                               # 2 ТБ по размеру: больше предела договора
    size, db = rsvzone.rep_sizes()
    assert db == 10 * MB and len(rep) <= size <= len(rep) + MB, (size, len(rep))


def test_a_link_in_place_of_the_snapshot_is_not_counted(tmp_path):
    real = tmp_path / "elsewhere.bin"
    real.write_bytes(seal.snapshot_seal(seal.new_k(), {"pkg_gen": 9, "at": ""}, b"\0" * MB))
    rsvzone.REP_PATH.parent.mkdir(parents=True, exist_ok=True)
    rsvzone.REP_PATH.symlink_to(real)
    assert rsvzone.rep_sizes() == (0, 0)


def test_an_opening_with_a_huge_sparse_snapshot_starts_under_a_bounded_ceiling(host):
    with open(config.DATA_DIR / "reserve" / "guest.pkg", "wb") as f:
        f.truncate(1 * MB)
    rep = _rep_file(90 * MB)
    with open(rsvzone.REP_PATH, "r+b") as f:
        f.truncate(2 << 40)
    host.svc._rsvopen_launch({})
    size, _db = rsvzone.rep_sizes()
    assert _ceiling(host) == f"{rsvzone.open_memory_mb(1 * MB, 90 * MB, size)}M"
    assert size < len(rep) + MB


# ── ручной запуск процесса открытия ─────────────────────────────────────────

def _store(*, fresh: bool) -> None:
    for sub in ("data", "conf", "awg"):
        (rsvzone.RUN_DIR / sub).mkdir(parents=True, exist_ok=True)
    if not fresh:
        (rsvzone.RUN_DIR / "data" / "bot.db").symlink_to("/var/lib/awg-bot/bot.db")


def test_a_manual_run_on_a_store_left_by_the_former_guest_writes_nothing(monkeypatch, capsys):
    _store(fresh=False)
    monkeypatch.setattr(intake, "_mounted", lambda path: True)
    touched = []
    monkeypatch.setattr(rsvzone, "store", lambda *a, **kw: touched.append("store"))
    monkeypatch.setattr(rsvzone, "take", lambda *a, **kw: touched.append("take"))
    before = sorted(str(p.relative_to(rsvzone.RUN_DIR)) for p in rsvzone.RUN_DIR.rglob("*"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"k": "ab" * 32})))
    assert rsvopen.main([]) == 1
    assert touched == []
    assert sorted(str(p.relative_to(rsvzone.RUN_DIR)) for p in rsvzone.RUN_DIR.rglob("*")) == before
    assert rsvzone.open_status().get("step") == "fail" and rsvzone.open_status().get("pre_m") == "1"
    assert capsys.readouterr().out.startswith("fail ")


def test_a_manual_run_on_a_fresh_store_passes_the_check(monkeypatch):
    _store(fresh=True)
    monkeypatch.setattr(intake, "_mounted", lambda path: True)
    intake.store_fresh_check()                            # без отказа


def test_a_store_that_is_not_mounted_is_not_judged(monkeypatch):
    _store(fresh=False)
    monkeypatch.setattr(intake, "_mounted", lambda path: False)
    intake.store_fresh_check()                            # смонтирует заново сам процесс через службу хоста


def test_a_launch_by_the_host_service_is_not_judged(monkeypatch, tmp_path):
    """Со входом от службы хоста хранилище уже смонтировано ею заново — проверки нет."""
    _store(fresh=False)
    monkeypatch.setattr(intake, "_mounted", lambda path: True)
    seen = []
    monkeypatch.setattr(rsvopen, "store_fresh_check", lambda: seen.append("check"))
    entry = tmp_path / "in-01.json"
    entry.write_text("{}", encoding="utf-8")
    rsvopen.main(["--input", str(entry)])
    assert seen == []
