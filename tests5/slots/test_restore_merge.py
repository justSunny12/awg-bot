"""Шаги слияния восстанавливаемой копии у слотов. Ранний: строки слотов копии, которые не встают из копии,
уходят до шагов модулей — без журнала снятых и без вызова службы хоста. Обычный: строки текущих слотов —
живые с перенесённым устройством, записи копии на их местах, не занятые переносом, — прочь, токены ботов
шлюзов и файлы линков — по судьбе слота.

Цена ошибки: уход записи устройства под строкой слота копии читается как снятие слота — в журнале снятых
появляется слот, которого никто не снимал, его ключи пропадают, а после старта сверка зовёт службу хоста
снимать линк живого шлюза; устройство снятого слота остаётся «шлюзом» без слота; запись копии с ключами
прежнего шлюза остаётся пиром; живой шлюз теряет токен своего бота или получает чужой.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from awgbot.agent.kernel.merging import MergeError
from awgbot.agent.slots import _merge
from tests5.fixtures.restore420 import scenarios as S
from tests5.service.backups import _corpus as C

SLOTS = "SELECT id, device_id FROM gateways ORDER BY id"
REMOVED = "SELECT value FROM st_slots WHERE key = 'gw_removed'"
ENV = "agent/secrets.env"
COPY_TOKENS = b"GW_BOT_TOKEN_1=111:DUMMYcopy\nGW_BOT_TOKEN_3=333:DUMMYcopy\n"
ROW = "SELECT id, device_id, link_if, link_port, link_cidr, label FROM gateways"


def _gateway(path, key):
    return C.rows(path, ("devices",), "SELECT is_gateway FROM devices WHERE public_key = ?", (key,))


def _live_env(text: str):
    def put(etc):
        (etc / "agent" / "secrets.env").write_text(text, encoding="utf-8")
    return put


def _env(got) -> dict[str, str]:
    return dict(line.split("=", 1) for line in got.m.files[ENV].decode().splitlines())


def test_on_the_other_line_the_rows_of_the_current_slots_of_the_copy_go_before_the_devices(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_restored"))
    assert C.rows(got.result, ("gateways",), SLOTS) == C.rows(got.copy, ("gateways",), SLOTS)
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


def test_the_steps_emit_no_events(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_removed_added_address"))
    q = "SELECT COUNT(*) FROM ev_outbox"
    assert C.rows(got.result, ("ev_outbox",), q) == C.rows(got.copy, ("ev_outbox",), q)


# ── обычный шаг ─────────────────────────────────────────────────────────────

def test_the_live_row_of_a_current_slot_comes_with_the_moved_device(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_same"))
    live = C.rows(tmp_path / "live.db", ("gateways",), ROW)
    have = C.rows(got.result, ("gateways",), ROW)
    assert [r[0] for r in have] == [r[0] for r in live] == [1]
    assert have[0][1] == got.m.ids.get("device", "live", live[0][1])
    assert have[0][2:] == live[0][2:]


def test_the_copy_records_on_the_places_of_current_slots_not_taken_go_without_the_journal(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_device"))
    assert _gateway(got.result, S.key(10)) == []
    assert C.rows(got.result, ("st_slots",), REMOVED) == C.rows(tmp_path / "live.db", ("st_slots",), REMOVED)


def test_a_live_row_that_does_not_fit_fails_the_merge(tmp_path):
    def clash(copy, _live):
        C.write(copy, "INSERT INTO gateways (id, device_id, link_if, link_port, link_cidr, label, created_at) "
                "VALUES (2, 2, 'awglink2', 999, '10.99.99.8/30', '', '2026-06-01T10:00:00+03:00')")
        C.write(_live, "UPDATE gateways SET link_if = 'awglink2' WHERE id = 1")
    with pytest.raises(MergeError):
        C.merge(tmp_path, S.by_name("clean_same"), before=clash)


@pytest.mark.parametrize("old", [False, True], ids=["schema", "old-column"])
def test_the_live_row_goes_without_the_preferred_mark(tmp_path, old):
    """Признака «предпочтительный» нет: строка текущего слота встаёт колонками этой схемы — и когда столбца признака
    во второй базе нет, и когда он там остался (прежний вид), — в результат признак не пишется."""
    def mark(copy, live):
        if old:
            C.write(live, "ALTER TABLE gateways ADD COLUMN preferred INTEGER NOT NULL DEFAULT 0")
            C.write(live, "UPDATE gateways SET preferred = 1")
    got = C.merge(tmp_path, S.by_name("clean_same"), before=mark)
    with sqlite3.connect(got.result) as con:
        cols = [r[1] for r in con.execute("PRAGMA table_info(gateways)")]
        ids = [r[0] for r in con.execute("SELECT id FROM gateways ORDER BY id")]
    assert "preferred" not in cols
    assert ids == [n for n, _ in S.by_name("clean_same").cases], "строка текущего слота не встала"


def test_the_tokens_of_current_slots_are_live_the_rest_from_the_copy(tmp_path):
    got = C.merge(tmp_path, S.by_name("clean_added"), files={ENV: COPY_TOKENS},
                  etc=_live_env("GW_BOT_TOKEN_1=111:DUMMYlive\nGW_BOT_TOKEN_2=222:DUMMYlive\n"))
    assert _env(got) == {"GW_BOT_TOKEN_1": "111:DUMMYlive", "GW_BOT_TOKEN_2": "222:DUMMYlive",
                         "GW_BOT_TOKEN_3": "333:DUMMYcopy"}


def test_on_the_other_line_the_join_tokens_are_live_as_the_join_records(tmp_path):
    """Записи заявок `gw_join_N` при восстановлении — живые: токены, введённые к ним, — тоже живые, а не копии."""
    copy = COPY_TOKENS + b"GW_JOIN_BOT_TOKEN_2=222:DUMMYcopyjoin\n"
    got = C.merge(tmp_path, S.by_name("clean_added"), files={ENV: copy},
                  etc=_live_env("GW_BOT_TOKEN_1=111:DUMMYlive\nGW_JOIN_BOT_TOKEN_3=333:DUMMYlivejoin\n"))
    assert _env(got) == {"GW_BOT_TOKEN_1": "111:DUMMYlive", "GW_BOT_TOKEN_3": "333:DUMMYcopy",
                         "GW_JOIN_BOT_TOKEN_3": "333:DUMMYlivejoin"}


def test_the_token_of_a_removed_slot_goes_and_a_current_without_a_live_token_too(tmp_path):
    removed = C.merge(tmp_path / "removed", S.by_name("clean_removed"), files={ENV: COPY_TOKENS})
    assert _env(removed) == {"GW_BOT_TOKEN_3": "333:DUMMYcopy"}
    bare = C.merge(tmp_path / "bare", S.by_name("clean_same"), files={ENV: COPY_TOKENS}, etc=_live_env(""))
    assert _env(bare) == {"GW_BOT_TOKEN_3": "333:DUMMYcopy"}


def test_on_the_same_line_the_live_secrets_stay(tmp_path):
    got = C.merge(tmp_path, S.by_name("same_same"), files={ENV: COPY_TOKENS})
    assert ENV not in got.m.files


def test_the_link_files_come_from_the_copy_only_for_a_slot_restored_from_it(tmp_path):
    files = {"awg/awglink.conf": b"[Interface]\n", "root/gw-awglink.conf": b"[Interface]\n# gw\n"}
    restored = C.merge(tmp_path / "restored", S.by_name("clean_restored"), files=files)
    assert {k: restored.m.files[k] for k in files} == files
    current = C.merge(tmp_path / "current", S.by_name("clean_same"), files=files)
    assert not set(files) & set(current.m.files)


GWKEEP = "SELECT value FROM st_slots WHERE key = 'gwkeep_1'"


@pytest.mark.parametrize("name", ["same_same", "clean_same", "foreign_same"])
def test_a_current_slot_keeps_its_live_gateway_settings_copy_on_either_line(tmp_path, name):
    """Шлюз — источник правды о своих настройках: у текущего слота копия его настроек — живая как есть, без
    предложения вернуть блок из копии сервера."""
    sc = S.by_name(name)
    got = C.merge(tmp_path, sc)
    assert C.rows(got.result, ("st_slots",), GWKEEP) == [(dict(sc.live.state)["gwkeep_1"],)]


@pytest.mark.parametrize("name", ["clean_restored", "unreadable_same"])
def test_a_slot_from_the_copy_takes_the_copy_block_without_marks(tmp_path, name):
    """Слот, встающий из копии, и любой при нечитаемой живой — блок копии как есть: на приветствие шлюз получит
    `keep_ok` и пришлёт своё."""
    sc = S.by_name(name)
    got = C.merge(tmp_path, sc)
    assert C.rows(got.result, ("st_slots",), GWKEEP) == [(dict(sc.copy.state)["gwkeep_1"],)]


def test_the_copy_block_loses_only_the_mark_of_a_question_asked_back_then():
    raw = json.dumps({"v": 1, "hash": "copy", "traffic": {"rx": 1}})
    assert _merge.copied(raw) == raw
    asked = json.dumps({"v": 1, "hash": "copy", "traffic": {"rx": 1}, "asked": "device"})
    assert json.loads(_merge.copied(asked)) == {"v": 1, "hash": "copy", "traffic": {"rx": 1}}
    assert _merge.copied("not json") == "" and _merge.copied("[1]") == "" and _merge.copied(None) == ""


def test_with_no_token_put_or_dropped_the_secrets_of_the_copy_stay_byte_for_byte(tmp_path):
    raw = b"# copy secrets\nGW_BOT_TOKEN_3=333:DUMMYcopy\n\nOTHER = kept as written\n"
    got = C.merge(tmp_path, S.by_name("clean_restored"), files={ENV: raw}, etc=_live_env(""))
    assert got.m.files[ENV] == raw


def test_a_live_token_out_of_form_fails_the_merge(tmp_path):
    with pytest.raises(MergeError):
        C.merge(tmp_path, S.by_name("clean_same"), files={ENV: COPY_TOKENS},
                etc=_live_env("GW_BOT_TOKEN_1=111 DUMMY=live\n"))
