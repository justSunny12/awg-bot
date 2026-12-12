"""Связь сервера со шлюзами при возврате на прежнюю версию (`slots/store/linkkeep.py`, `kernel.state.kept/keep_put`,
поле `rollback` реестра владения): строки линков слотов, ключи `rollback = "current"`, порт канала и адреса сервера
нынешней базы и настроек переносятся в возвращённые; прочее остаётся из снимка.

Цена ошибки: откат после смены ключей линка, порта канала или адреса сервера оставляет сервер на прежних, а шлюз —
на нынешних: шлюз без управления; ключ, которого сейчас нет (смена ключей закончилась после снимка), остаётся в
возвращённой базе — прежняя версия доводит чужую смену; слот, подключённый после снимка, сиротой ложится ключами в
базу, где его нет; частичный перенос (строки легли, ключи нет) — сервер наполовину на прежнем.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import shutil
import re
import sqlite3
import tomllib
from pathlib import Path

import pytest

from awgbot.agent.configs.model import SELF_HOST, SERVER_HOST
from awgbot.agent.kernel import conf, state
from awgbot.agent.kernel.errors import DbFileError
from awgbot.agent.slots.model import CHANNEL_PORT
from awgbot.agent.slots.store import linkkeep
from awgbot.agent.wire import keys as wire_keys
from awgbot.proto import owners
from tests5.kit.db import kernel_db, module_def

ROOT = Path(__file__).resolve().parents[3]
AT = "2026-12-12T00:00:00+00:00"


def _base(path: Path, rows: dict[int, tuple[str, int, str]], keys: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    kernel_db(path, (module_def("devices"), module_def("slots"))).close()
    con = sqlite3.connect(path)
    for n, (lif, port, cidr) in rows.items():
        con.execute("INSERT INTO gateways (id, device_id, link_if, link_port, link_cidr, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)", (n, 100 + n, lif, port, cidr, AT))
    for k, v in keys.items():
        con.execute("INSERT INTO st_slots (key, value, updated_at) VALUES (?, ?, ?)", (k, v, AT))
    con.commit()
    con.close()
    return path


def _etc(path: Path, **values: object) -> Path:
    (path / "agent").mkdir(parents=True, exist_ok=True)
    files = conf.Files(path)
    files.declare(linkkeep.SETTINGS)
    for decl in linkkeep.SETTINGS:
        if decl.key in values:
            files.put(decl, values[decl.key])
    return path


def _rows(path: Path) -> dict[int, tuple[str, int, str]]:
    con = sqlite3.connect(path)
    try:
        return {int(r[0]): (str(r[1]), int(r[2]), str(r[3]))
                for r in con.execute("SELECT id, link_if, link_port, link_cidr FROM gateways")}
    finally:
        con.close()


def _keys(path: Path) -> dict[str, str]:
    con = sqlite3.connect(path)
    try:
        return {str(k): str(v) for k, v in con.execute("SELECT key, value FROM st_slots")}
    finally:
        con.close()


def _conf(etc: Path) -> dict[str, object]:
    files = conf.Files(etc, read_only=True)
    files.declare(linkkeep.SETTINGS)
    got = files.files()
    return {d.key: got.get(d.file, {}).get(d.key, d.default) for d in linkkeep.SETTINGS}


NOW_ROWS = {1: ("awglink", 51900, "10.77.0.0/30"), 2: ("awglink2", 51821, "10.77.0.4/30"),
            4: ("awglink4", 51824, "10.77.0.12/30")}
SNAP_ROWS = {1: ("awglink", 51821, "10.77.0.0/30"), 2: ("awglink2", 51900, "10.77.0.4/30"),
             3: ("awglink3", 51823, "10.77.0.8/30")}


@pytest.fixture
def pair(tmp_path):
    """Нынешняя база и настройки (после обновления) и возвращённые (снимок): слот 4 подключён после снимка, слот 3
    снят после него, порты линков слотов 1 и 2 поменялись местами."""
    now = _base(tmp_path / "now.db", NOW_ROWS, {
        "gwlink_rekey_1": "DUMMY-rekey-now", "gw_join_4": "DUMMY-join-of-a-new-slot", "gw_chport_prev": "8787|DUMMY",
        "gw_chport_cur": "8800", "gwcfg_gen_1": "now"})
    snap = _base(tmp_path / "prev-data" / "db" / "bot.db", SNAP_ROWS, {
        "gwlink_rekey_2": "DUMMY-rekey-finished-after-the-snapshot", "gwlink_rekey_3": "DUMMY-rekey-of-a-removed-slot",
        "gw_chport_cur": "8787", "gwcfg_gen_1": "snap"})
    now_etc = _etc(tmp_path / "now-etc", **{CHANNEL_PORT.key: 8800, SERVER_HOST.key: "vpn.example.org"})
    snap_etc = _etc(tmp_path / "snap-etc", **{CHANNEL_PORT.key: 8787, SERVER_HOST.key: "old.example.org",
                                              SELF_HOST.key: "203.0.113.5"})
    return now, snap, now_etc, snap_etc


def test_the_link_of_slots_in_both_bases_is_carried_and_the_rest_stays_as_the_snapshot(pair):
    now, snap, now_etc, snap_etc = pair
    rec = linkkeep.take(now, now_etc, linkkeep.rows(snap))
    assert linkkeep.put(snap, snap_etc, rec) == []
    assert _rows(snap) == {1: NOW_ROWS[1], 2: NOW_ROWS[2], 3: SNAP_ROWS[3]}, "линки слотов обеих баз не нынешние"
    assert _keys(snap) == {
        "gwlink_rekey_1": "DUMMY-rekey-now",               # идущая смена ключей — нынешняя
        "gwlink_rekey_3": "DUMMY-rekey-of-a-removed-slot",  # слот только из снимка — каким его знает снимок
        "gw_chport_prev": "8787|DUMMY", "gw_chport_cur": "8800",
        "gwcfg_gen_1": "snap",                              # ключ «из снимка» не тронут
    }, "смена ключей, кончившаяся после снимка, осталась, или слот после снимка лёг сиротой"
    assert _conf(snap_etc) == {CHANNEL_PORT.key: 8800, SERVER_HOST.key: "vpn.example.org", SELF_HOST.key: ""}


def test_a_taken_link_value_carries_nothing(pair, tmp_path):
    """Порт линка нынешнего слота 1 занят в снимке слотом, снятым после него (3), — ни одной строки и ни одного
    ключа: связь наполовину хуже, чем связь снимка."""
    now, snap, now_etc, snap_etc = pair
    con = sqlite3.connect(snap)
    con.execute("UPDATE gateways SET link_port = 51999 WHERE id = 2")
    con.execute("UPDATE gateways SET link_port = 51900 WHERE id = 3")
    con.commit()
    con.close()
    rows, keys = _rows(snap), _keys(snap)
    missed = linkkeep.put(snap, snap_etc, linkkeep.take(now, now_etc, linkkeep.rows(snap)))
    assert missed and "линки и записи слотов" in missed[0], missed
    assert (_rows(snap), _keys(snap)) == (rows, keys), "отказ переноса оставил его половину"


def test_the_record_carries_no_secret_of_the_link(pair):
    now, snap, now_etc, _ = pair
    rec = linkkeep.take(now, now_etc, linkkeep.rows(snap))
    assert set(rec) == {"form", "rows", "state", "conf", "keep"} and rec["form"] == linkkeep.FORM
    assert rec["keep"] == ["awglink", "awglink2"], "линки слотов обеих баз названы не все или лишние"
    assert "PrivateKey" not in repr(rec)


def test_after_names_the_slots_connected_after_the_snapshot(pair):
    now, snap, *_ = pair
    assert linkkeep.after(now, linkkeep.rows(snap)) == ["слот 4"]


def test_a_number_taken_by_another_gateway_is_not_the_same_slot(pair):
    """Слот 2 сняли после обновления, номер занял другой шлюз (другое устройство аплинка): это не тот же слот —
    его линк не переносится в строку прежнего шлюза, его конфиг не остаётся нынешним, а перед словом он назван."""
    now, snap, now_etc, snap_etc = pair
    con = sqlite3.connect(now)
    con.execute("UPDATE gateways SET device_id = 777 WHERE id = 2")
    con.execute("UPDATE gateways SET link_port = 51950 WHERE id = 1")     # порт слота 1 — без столкновения со снимком
    con.commit()
    con.close()
    rec = linkkeep.take(now, now_etc, linkkeep.rows(snap))
    assert rec["keep"] == ["awglink"]
    assert linkkeep.after(now, linkkeep.rows(snap)) == ["слот 2", "слот 4"]
    assert linkkeep.put(snap, snap_etc, rec) == []
    assert _rows(snap)[2] == SNAP_ROWS[2], "линк другого шлюза лёг в строку прежнего"


# ── реестр ───────────────────────────────────────────────────────────────────

LINK_RECORDS = ("st_slots", "st_gw_rekey", "st_gw_join")


def test_the_records_where_the_link_lives_state_their_choice():
    raw = tomllib.loads((ROOT / "awgbot/proto/owners.toml").read_text(encoding="utf-8"))["state"]
    missing = [t for t in LINK_RECORDS if "rollback" not in raw[t]]
    assert missing == [], f"у записей связи выбор при возврате не записан: {missing}"


def test_only_the_link_stays_current_on_the_return():
    got = {(k.table, k.form) for k in owners.load().state if k.rollback == "current"}
    assert got == {("st_slots", f) for f in ("gw_chport_cur", "gw_chport_prev", "gwlink_rekey_N",
                                             "gwlink_rekey_cancel_N", "gw_join_N", "gw_link_port_hand_N",
                                             "gwlink_srv_ep_N")} \
        | {("st_gw_rekey", f) for f in ("state", "next", "prev")} | {("st_gw_join", "join")}


def test_the_return_choice_is_one_of_two():
    with pytest.raises(owners.OwnersError):
        owners._state_keys("[state.st_x]", {"keys": ["a"], "data": [], "rollback": "both"}, "st_x", "agent.x")


# ── форма связи ──────────────────────────────────────────────────────────────

KNOWN = {1: "5348ec8a"}           # номер формы → отпечаток; отпечаток сменился — подними FORM и неси перевод вниз


def _fingerprint() -> str:
    parts = sorted(f"{k.table}.{k.form}" for k in owners.load().state if k.rollback == "current")
    parts += list(linkkeep.ROW) + [linkkeep.SAME] + [d.key for d in linkkeep.SETTINGS]
    parts += [inspect.getsource(wire_keys.derive_key), inspect.getsource(wire_keys.read_privkey)]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:8]


def test_a_new_form_of_the_link_raises_its_number():
    assert KNOWN.get(linkkeep.FORM) == _fingerprint(), (
        f"форма связи сменилась ({_fingerprint()}) при номере {linkkeep.FORM}: подними FORM в linkkeep.py и "
        "PREV_LINK_FORM в prevlink.sh, перевод вниз — в prevlink.sh")


def test_the_script_and_the_entry_name_one_form():
    src = (ROOT / "install/lib/prevlink.sh").read_text(encoding="utf-8")
    assert re.search(r"^PREV_LINK_FORM=(\d+)", src, re.M).group(1) == str(linkkeep.FORM)  # type: ignore[union-attr]
    entry = (ROOT / "awgbot/agent/slots/store/linkkeep.py").read_text(encoding="utf-8")
    assert re.search(r"^FORM: Final = (\d+)$", entry, re.M), "номер формы не прочесть по файлу (prev_link_form_of)"


def test_kept_reads_only_the_current_forms(pair):
    now, *_ = pair
    con = sqlite3.connect(now)
    try:
        got = state.kept(con)
    finally:
        con.close()
    assert got == {"st_slots": {"gwlink_rekey_1": "DUMMY-rekey-now", "gw_join_4": "DUMMY-join-of-a-new-slot",
                                "gw_chport_prev": "8787|DUMMY", "gw_chport_cur": "8800"}}


def test_an_unread_snapshot_is_a_refusal_not_a_snapshot_without_slots(tmp_path, capsys):
    """База снимка не прочитана (на хосте — каталог закрыт для агента, читает root): отказ с причиной, а не «в снимке
    слотов нет» — иначе `after` назвал бы подключёнными после обновления все шлюзы, а `take` дал бы пустой `keep`."""
    with pytest.raises(DbFileError):
        linkkeep.rows(tmp_path / "none" / "bot.db")
    assert linkkeep.main(["rows", str(tmp_path / "none" / "bot.db")]) == 4
    out, err = capsys.readouterr()
    assert out == "" and "база снимка не прочитана" in err


def test_the_entry_takes_the_rows_of_the_snapshot_as_json(pair, capsys):
    """Агентская часть входа получает строки снимка готовыми (JSON от `rows`), пути к базе снимка у неё нет."""
    now, snap, now_etc, _ = pair
    assert linkkeep.main(["rows", str(snap)]) == 0
    got = capsys.readouterr().out.strip()
    assert linkkeep.main(["after", str(now), got]) == 0
    assert capsys.readouterr().out.strip() == "слот 4"
    assert linkkeep.main(["take", str(now), str(now_etc), got]) == 0
    assert json.loads(capsys.readouterr().out) == linkkeep.take(now, now_etc, linkkeep.rows(snap))


def test_reading_the_snapshot_changes_no_byte_of_its_files(pair, tmp_path):
    """Снимок сверяется по sha256 своих файлов, а чтение базы в режиме WAL на месте заводит и переписывает `-shm`:
    `rows` читает копию — ни байт, ни время изменения файлов снимка не меняются, новых файлов рядом не появляется."""
    now, snap, *_ = pair
    snapdir = tmp_path / "copy-of-the-snapshot" / "db"
    snapdir.mkdir(parents=True)
    live = sqlite3.connect(snap)
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("UPDATE gateways SET link_port = link_port WHERE id = 1")
    live.commit()                                         # -wal и -shm при живом соединении — как у снимка упавшего агента
    for suffix in ("", "-wal", "-shm"):
        src = Path(str(snap) + suffix)
        if src.exists():
            (snapdir / ("bot.db" + suffix)).write_bytes(src.read_bytes())
    live.close()

    def state() -> dict[str, tuple[str, int]]:
        return {f.name: (hashlib.sha256(f.read_bytes()).hexdigest(), f.stat().st_mtime_ns) for f in snapdir.iterdir()}
    before = state()
    assert "bot.db-shm" in before and "bot.db-wal" in before, before
    got = linkkeep.rows(snapdir / "bot.db")
    assert state() == before, "чтение снимка изменило его файлы"
    assert sorted(p.name for p in snapdir.parent.iterdir()) == ["db"], "каталог чтения снимка остался"
    assert got and set(got) <= {"1", "2", "3"}, got


def test_a_link_in_place_of_the_snapshot_base_or_its_journal_is_a_refusal(pair, tmp_path):
    _now, snap, *_ = pair
    one = tmp_path / "one" / "db"
    one.mkdir(parents=True)
    (one / "bot.db").symlink_to(snap)
    with pytest.raises(DbFileError):
        linkkeep.rows(one / "bot.db")
    two = tmp_path / "two" / "db"
    two.mkdir(parents=True)
    (two / "bot.db").write_bytes(Path(snap).read_bytes())
    (two / "bot.db-wal").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(DbFileError):
        linkkeep.rows(two / "bot.db")                    # без журнала база читалась бы без последних записей


def test_a_slot_whose_link_got_another_name_is_not_the_same_slot(pair):
    """То же устройство на том же номере, но линк под другим именем (снят и подключён заново после переезда базового
    интерфейса): не «тот же слот» — не в `keep`, запись его строки не переносит, перед словом он назван."""
    now, snap, now_etc, snap_etc = pair
    snap_rows = linkkeep.rows(snap)
    n = "1"                                               # в заготовке у слота 1 то же устройство в обеих базах
    con = sqlite3.connect(now)
    con.execute("UPDATE gateways SET link_if = ? WHERE id = ?", ("awgother" + n, int(n)))
    con.commit()
    con.close()
    rec = linkkeep.take(now, now_etc, snap_rows)
    assert "awgother" + n not in rec["keep"] and str(snap_rows[n]["link_if"]) not in rec["keep"], rec["keep"]
    assert f"слот {n}" in linkkeep.after(now, snap_rows)
    before = linkkeep.rows(snap)
    # в заготовке порты слотов 1 и 2 обменяны: без этого слота перенос упирается в занятое значение — не ложится
    # ничего (скрипт уводит всю связь в снимок), строки снимка целы
    assert linkkeep.put(snap, snap_etc, rec) == [f"{linkkeep.LINKS_MISSED} (DbFileError)"]
    assert linkkeep.rows(snap) == before


def test_a_renamed_link_stays_the_snapshot_row_while_the_other_slot_is_carried(pair):
    """Без обмена портов: слот с линком под другим именем остаётся строкой снимка, второй слот переносится."""
    now, snap, now_etc, snap_etc = pair
    con = sqlite3.connect(now)
    con.execute("UPDATE gateways SET link_port = -1 WHERE id = 1")
    con.execute("UPDATE gateways SET link_port = 51900 WHERE id = 2")
    con.execute("UPDATE gateways SET link_port = 51821, link_if = 'awgother1' WHERE id = 1")
    con.commit()
    con.close()
    snap_rows = linkkeep.rows(snap)
    rec = linkkeep.take(now, now_etc, snap_rows)
    assert rec["keep"] == ["awglink2"], rec["keep"]
    assert linkkeep.put(snap, snap_etc, rec) == []
    got = linkkeep.rows(snap)
    assert got["1"] == snap_rows["1"], "слот с другим именем линка перенесён"
    assert (got["2"]["link_if"], got["2"]["link_port"]) == ("awglink2", 51900)


def test_an_unset_setting_leaves_the_returned_file_byte_for_byte(tmp_path):
    """Ни нынче, ни в возвращённом файле настройка связи не задана (пустой ключ с комментарием шаблона): перенос файл
    не трогает — прежде снимал строки ключа вместе с подсказкой при каждом откате на сервере без `self_host`."""
    template = Path(__file__).resolve().parents[3] / "conf" / "agent"
    now_etc, snap_etc = tmp_path / "now-etc", tmp_path / "snap-etc"
    for etc in (now_etc, snap_etc):
        shutil.copytree(template, etc / "agent")
    db = _base(tmp_path / "now.db", NOW_ROWS, {})
    snapdb = _base(tmp_path / "prev-data" / "db" / "bot.db", NOW_ROWS, {})
    before = {p.name: p.read_bytes() for p in (snap_etc / "agent").iterdir()}
    rec = linkkeep.take(db, now_etc, linkkeep.rows(snapdb))
    assert all(v is None for v in rec["conf"].values()), rec["conf"]
    assert linkkeep.put(snapdb, snap_etc, rec) == []
    after = {p.name: p.read_bytes() for p in (snap_etc / "agent").iterdir()}
    assert after == before, "перенос переписал возвращённый файл настроек без нужды"


def test_a_base_outside_a_db_directory_of_a_snapshot_is_a_refusal(pair, tmp_path):
    """Каталог чтения ложится в снимок рядом с `db/`: база не там — отказ, а не каталог в чужом месте."""
    _now, snap, *_ = pair
    other = tmp_path / "loose.db"
    other.write_bytes(Path(snap).read_bytes())
    with pytest.raises(DbFileError):
        linkkeep.rows(other)


def test_an_empty_string_setting_is_unset(pair, tmp_path):
    """Пустая строка, вписанная руками, — то же «не задано»: запись не несёт `''`."""
    now, snap, now_etc, _ = pair
    files = conf.Files(now_etc)
    files.declare(linkkeep.SETTINGS)
    files.put(SELF_HOST, "")
    assert linkkeep.take(now, now_etc, linkkeep.rows(snap))["conf"][SELF_HOST.key] is None
