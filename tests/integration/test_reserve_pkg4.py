"""Пакет переезда `pkg4` у основы и резерва: версия записи, части по файлам каталогов
частей без номера администратора; пакет прежней версии записи — отказ приёма до
записи, а оставшийся на диске резерва с прошлого выпуска — не «на месте» и снимается
первым тактом без хранилища журнала основы; возможности пары.

Цена ошибки: прежний пакет «на месте» — направление к себе готово, кворум запускает
открытие, которое заведомо сорвётся, а основа не пришлёт новый (резерв называет в `st`
тот же отпечаток); снятое вместе с ним хранилище журнала — гость поднимется из снимка
без событий после него.
"""
from __future__ import annotations

import hashlib
import json

import pytest

from awgbot.common import config, pairid1
from awgbot.domain.services.reserve import compat
from awgbot.util.rsvpkg import seal

from tests.integration.test_reserve_package import _receive, _tick, built, clock, paired

pytestmark = pytest.mark.integration
__all__ = ["built", "clock", "paired"]


def _prior(blob: bytes) -> bytes:
    """Тот же пакет с прежней версией записи и верным отпечатком."""
    raw = bytearray(blob)
    raw[4] = seal.FORMAT - 1
    body = bytes(raw[:-32])
    return body + hashlib.blake2b(body, digest_size=32, person=seal._PERSON).digest()


def _pkg_file():
    return config.DATA_DIR / "reserve" / "guest.pkg"


# ── сборка ───────────────────────────────────────────────────────────────────

def test_the_package_is_of_the_current_record_with_the_parts_of_its_format(paired, built):
    blob = bytes.fromhex(built["blob"])
    assert seal.record_of(blob) == seal.FORMAT == pairid1.PKG_RECORD
    parts = seal.open_parts(blob, paired.reserve_k())
    # часть меню чатов (ui) основа кладёт всегда — необязательна она только для приёма
    assert set(parts) == set(pairid1.PKG_PARTS) - (pairid1.PKG_PARTS_OPTIONAL - {"ui"}) - {seal.DB_PART}, sorted(parts)
    assert seal.open_blob(blob, paired.reserve_k()).size > 0
    for part in ("conf.agent", "conf.bot", "app_guest"):
        assert parts[part] and all(f.startswith(("agent/", "bot/")) for f in parts[part]), (part, sorted(parts[part]))
    assert parts["conf.bot"]["bot/bot.env"] == {"BOT_TOKEN": config.BOT_TOKEN}
    assert "ADMIN_ID" not in json.dumps(parts), "номер администратора уехал в пакете"


# ── приём ────────────────────────────────────────────────────────────────────

def test_a_package_of_the_prior_record_is_refused_and_not_stored(paired, built):
    blob = _prior(bytes.fromhex(built["blob"]))
    assert _receive(paired, built, blob=blob, fp=seal.digest(blob)) == ("pkg_bad", seal.PRIOR)
    assert not _pkg_file().exists() and not paired.rsv_get("rsv_pkg_in")


# ── прежний пакет на диске резерва ───────────────────────────────────────────

@pytest.fixture()
def prior_on_disk(paired, built):
    """Резерв после обновления обеих сторон: пакет прошлого выпуска с записью о нём и
    хранилище журнала основы рядом."""
    assert _receive(paired, built) == ("pkg_ok", "")
    _pkg_file().write_bytes(_prior(bytes.fromhex(built["blob"])))
    keep = config.DATA_DIR / "reserve" / "jrn"
    keep.mkdir(parents=True, exist_ok=True)
    (keep / "DUMMY-segment").write_bytes(b"DUMMY")
    paired.rsv_put("rsv_jrn_in", {"line": "DUMMY-line"})
    _restarted(paired)
    return keep


def _restarted(svc) -> None:
    """Процесс поднялся заново (после обновления): проверка пакета на диске — его первым тактом."""
    svc.__dict__.pop("_rsv_pkg_in_checked", None)


def test_a_prior_package_on_disk_is_not_present_until_it_is_dropped(paired, prior_on_disk):
    assert paired.rsv_get("rsv_pkg_in").get("gen") and _pkg_file().exists(), "условие теста"
    assert paired.reserve_pkg_in_present() is False


def test_the_first_tick_drops_the_prior_package_and_keeps_the_journal_store(paired, prior_on_disk, clock):
    _tick(paired, clock)
    assert not _pkg_file().exists() and not paired.rsv_get("rsv_pkg_in")
    assert paired.reserve_pkg_in_named() == {"gen": 0, "fp": ""}, "st назвал бы пакет, которого нет"
    assert (prior_on_disk / "DUMMY-segment").exists() and paired.rsv_get("rsv_jrn_in") == {"line": "DUMMY-line"}


def test_a_current_package_on_disk_stays_after_the_tick(paired, built, clock):
    assert _receive(paired, built) == ("pkg_ok", "")
    _tick(paired, clock)
    assert _pkg_file().exists() and paired.reserve_pkg_in_present()


def test_while_the_guest_runs_the_prior_package_waits_for_a_free_zone(paired, prior_on_disk, clock, monkeypatch):
    monkeypatch.setattr(paired, "reserve_in", lambda: "serving")
    _tick(paired, clock)
    assert _pkg_file().exists() and paired.rsv_get("rsv_pkg_in").get("gen"), "пакет снят из-под гостя"
    monkeypatch.setattr(paired, "reserve_in", lambda: "idle")
    _tick(paired, clock)
    assert not _pkg_file().exists() and not paired.rsv_get("rsv_pkg_in")


def test_a_prior_file_under_a_bare_record_goes_and_the_record_stays(paired, built, clock):
    """Вторая сторона без новой формы: её пакет отмечен без записи (`bare`), а файл прошлого
    выпуска ещё лежит — уходит файл, отметка остаётся."""
    _pkg_file().parent.mkdir(parents=True, exist_ok=True)
    _pkg_file().write_bytes(_prior(bytes.fromhex(built["blob"])))
    paired.rsv_put("rsv_pkg_in", {"bare": {"gen": 4, "fp": "DUMMY-fp", "at": "x"}})
    _restarted(paired)
    _tick(paired, clock)
    assert not _pkg_file().exists() and paired.rsv_get("rsv_pkg_in")["bare"]["gen"] == 4


# ── возможности ──────────────────────────────────────────────────────────────

def test_hello_and_st_name_the_one_package_format(paired):
    for body in (paired.reserve_hello_body(), paired.reserve_st_body()):
        assert pairid1.PKG in body["caps"] and not {"pkg2", "pkg3"} & set(body["caps"]), body["caps"]
        assert len(body["caps"]) <= pairid1.CAPS_MAX


def test_a_side_without_id1_is_told_the_prior_list_without_the_package_format(monkeypatch):
    """Второй стороне без `id1` — тот же перечень, что до смены формата (из прежних постоянных
    возможностей и журнала), без `pkg4`."""
    monkeypatch.setattr(compat, "tg_path_capable", lambda: False)
    before = list(pairid1.CAPS_PRIOR) + [pairid1.CAP] + list(pairid1.JOURNAL_CAPS_PRIOR)
    assert pairid1.prior_caps(compat.caps()) == pairid1.prior_caps(before)
    assert pairid1.PKG not in pairid1.prior_caps(compat.caps())
