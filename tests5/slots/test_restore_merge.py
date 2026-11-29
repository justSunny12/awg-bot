"""Ранний шаг слияния восстанавливаемой копии у слотов: строки слотов копии, которые не встают из копии, уходят
до шагов модулей — без журнала снятых и без вызова службы хоста.

Цена ошибки: уход записи устройства под строкой слота копии читается как снятие слота — в журнале снятых
появляется слот, которого никто не снимал, его ключи пропадают, а после старта сверка зовёт службу хоста
снимать линк живого шлюза; устройство снятого слота остаётся «шлюзом» без слота.
"""
from __future__ import annotations

from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C

SLOTS = "SELECT id, device_id FROM gateways ORDER BY id"
REMOVED = "SELECT value FROM st_slots WHERE key = 'gw_removed'"


def _gateway(path, key):
    return C.rows(path, ("devices",), "SELECT is_gateway FROM devices WHERE public_key = ?", (key,))


def test_on_the_other_line_the_rows_of_the_current_slots_of_the_copy_go_before_the_devices(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_same"))
    assert C.rows(got.result, ("gateways",), SLOTS) == []
    assert C.rows(got.result, ("st_slots",), REMOVED) == C.rows(tmp_path / "live.db", ("st_slots",), REMOVED)


def test_a_slot_removed_after_the_copy_goes_with_its_device_out_of_the_gateways_and_no_journal(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_removed"))
    assert C.rows(got.result, ("gateways",), SLOTS) == []
    assert _gateway(got.result, S.key(10)) == [(0,)]
    assert C.rows(got.result, ("st_slots",), REMOVED) == C.rows(tmp_path / "live.db", ("st_slots",), REMOVED)


def test_without_the_live_base_only_the_removed_slots_go(tmp_path):
    kept = C.merge(tmp_path / "same", S.by_name("unreadable_same"))
    assert C.rows(kept.result, ("gateways",), SLOTS) == [(1, 10)]
    gone = C.merge(tmp_path / "removed", S.by_name("unreadable_removed"))
    assert C.rows(gone.result, ("gateways",), SLOTS) == []
    assert _gateway(gone.result, S.key(10)) == [(0,)]


def test_on_the_same_line_the_live_rows_stay(tmp_path):
    got = C.merge(tmp_path, S.by_name("same_same"))
    assert C.rows(got.result, ("gateways",), SLOTS) == C.rows(tmp_path / "live.db", ("gateways",), SLOTS)


def test_the_early_step_emits_no_events(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_removed_added_address"))
    q = "SELECT COUNT(*) FROM ev_outbox"
    assert C.rows(got.result, ("ev_outbox",), q) == C.rows(got.copy, ("ev_outbox",), q)
