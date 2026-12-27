"""Копии: осмотр без закрытых ключей линков, уборка сирот с открытым содержимым, повторная отдача копии такта,
итог восстановления одной фиксацией, форма отпечатка и отказа службы хоста.

Цена ошибки: осмотр выгружает в память набор с закрытыми ключами ради двух открытых и называет «ключи сменились»
то, что просто не прочитано; открытый снимок базы с ключами или открытая база копии остаются на диске навсегда после
убитого процесса; перезапуск до доставки отдаёт ту же копию вторым событием; обрыв между снятием маркера итога и
записью ожидания теряет ожидание шлюзов; отпечаток не hex подставляется в путь файла; отказ службы хоста разбирается
у копий не так, как у всех модулей.
"""
from __future__ import annotations

import base64
import io
import os
import tarfile
import time
import tomllib
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.backups import _restore, merging
from awgbot.agent.backups import model as m
from awgbot.agent.backups.model import RestoreFailed, RestoreMerge, RestoreReport, SlotPlan
from awgbot.agent.backups.store import WAIT
from awgbot.agent.kernel import migrate
from awgbot.agent.wire.gwchan.prints import key_fp
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Fingerprint

from ._make import CONF_BYTES, PHRASE, UI_BYTES, fd_of, link, slot, why
from .test_inspect import copy_of
from .test_starts import run_step
from .test_ticks import done, month_due

GW = base64.b64encode(b"\x01" * 32).decode()
SRV = base64.b64encode(b"\x02" * 32).decode()
OLD_S = 2 * 3600


@pytest.fixture
def ready(b):
    b.phrase(PHRASE)
    return b


def _export_with_link(n: int) -> bytes:
    """Набор `backup` с конфигами линка слота `n`: пир в конфиге сервера — шлюз, в выданном шлюзу — сервер."""
    out = io.BytesIO()
    files = (("awg/awg0.conf", CONF_BYTES),
             (f"awg/awglink{n}.conf", f"[Interface]\nListenPort = 7001\n[Peer]\nPublicKey = {GW}\n".encode()),
             (f"root/gw-awglink{n}.conf", f"[Interface]\nAddress = 198.51.100.6/30\n[Peer]\nPublicKey = {SRV}\n".encode()))
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, body in files:
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(body), 0o600
            tar.addfile(info, io.BytesIO(body))
    return out.getvalue()


def _with_link(b) -> list[int]:
    """Слот 1 с линком; ответ — счётчик выгрузок набора `backup`."""
    calls = [0]

    def export(**_kw: Any) -> Any:
        calls[0] += 1
        return fd_of(_export_with_link(1), b.w.tmp / "export", "tar")
    b.w.slots = [slot(1)]
    b.w.host.reset("files.export").answer_with("files.export", export)
    return calls


def _slot_case(tmp: Path, prints: dict[str, str], *, unreadable: bool = False) -> str:
    """Случай слота 1 в плане: в копии и сейчас — тот же слот с тем же устройством; ключи линка копии — `GW`, `SRV`."""
    import sqlite3
    from datetime import datetime, timezone

    from awgbot.agent.backups import plan as _plan
    cur, copy = tmp / "cur.db", tmp / "copy.db"
    con = sqlite3.connect(cur)
    con.execute("CREATE TABLE gateways (id INTEGER, device_id INTEGER, link_if TEXT, label TEXT)")
    con.execute("CREATE TABLE devices (id INTEGER, name TEXT, public_key TEXT, twin_of INTEGER, client_id INTEGER)")
    con.execute("INSERT INTO gateways VALUES (1, 101, 'awglink1', '')")
    con.execute("INSERT INTO devices VALUES (101, 'Gw1', 'DUMMY-device', NULL, 1)")
    from awgbot.agent.kernel import state
    for t in state.tables():                           # таблицы состояния: база читается, а не «не читается»
        con.execute(f"CREATE TABLE {t.ref('')} (key TEXT PRIMARY KEY, value TEXT)")
    con.commit()
    con.close()
    sqlite3.connect(copy).close()
    meta = {"created_at": "2026-01-10 09:00", "gateways": [
        {"slot": 1, "link_if": "awglink1", "name": "Gw1", "label": "", "device_pub": "DUMMY-device", "twin_pub": "",
         "link_gw_pub": GW, "link_vps_pub": SRV}]}
    p = _plan.plan(meta, str(copy), None if unreadable else str(cur), prints=prints,
                   now=datetime(2026, 1, 11, tzinfo=timezone.utc))
    return next(s.case for s in p.slots if s.slot == 1)


# ── осмотр: ключи линков чтением слотов ──────────────────────────────────────

@pytest.mark.parametrize("keys, case", [(key_fp(GW, SRV), "same"), ("ffff 0000", "rekeyed"), ("", "unread")])
def test_an_unread_link_is_not_rekeyed(tmp_path, keys, case):
    assert _slot_case(tmp_path, {"awglink1": keys}) == case


@pytest.mark.parametrize("keys", ["ab12 cd34", ""])
def test_the_inspection_reads_link_keys_from_the_slots_without_the_private_set(ready, keys, monkeypatch):
    calls = _with_link(ready)
    data = copy_of(ready)
    calls[0] = 0
    ready.w.links[1] = link(1, keys=keys)

    per_slot: list[Any] = []

    def one(slot_: Any) -> Any:
        per_slot.append(slot_)
        return link(1, keys=keys)
    ready.w.slots_api.reset("link").answer_with("link", one)
    seen: list[dict[str, str]] = []
    from awgbot.agent.backups import plan as _plan
    orig = _plan.plan

    def spy(*a: Any, **kw: Any) -> Any:
        seen.append(dict(kw["prints"]))
        return orig(*a, **kw)
    monkeypatch.setattr(_plan, "plan", spy)
    ready.api.inspect(ready.blob(data), "a")
    assert seen == [{"awglink1": keys}], "ключи линка взяты не чтением слотов"
    assert calls[0] == 0, "осмотр выгрузил набор с закрытыми ключами"
    assert per_slot == [], "осмотр читает линк по слоту, а не все одним чтением"


def test_a_link_the_slots_cannot_read_is_an_empty_print(ready, monkeypatch):
    _with_link(ready)
    data = copy_of(ready)

    def broken(_slot: Any) -> Any:
        raise ApiError("unavailable", {"via": "peers"})
    ready.w.slots_api.reset("links").answer_with("links", lambda: broken(None))
    got = ready.api.inspect(ready.blob(data), "a")
    assert got.fp, "отказ чтения линка сорвал осмотр"


def test_unread_keys_are_the_same_slot_for_the_merge():
    from awgbot.agent.backups._plantypes import Plan, SlotPlan as Row
    a, b = Plan(line="same"), Plan(line="same")
    a.slots, b.slots = [Row(slot=1, case="same")], [Row(slot=1, case="unread")]
    assert a.signature() == b.signature(), "«ключи не прочитаны» разошлось с планом вопроса при слиянии"
    assert b.current_slots() == [1], "слот с непрочитанными ключами не остаётся текущим"


def test_the_inspection_reads_the_copy_base_stepped_like_the_merge(ready, monkeypatch):
    data = copy_of(ready)

    def rebuild(con: Any, ctx: migrate.Ctx) -> dict[str, migrate.Tally]:
        # шаг, перестраивающий таблицу: без операторов свежей схемы ему не из чего строить
        if not any("CREATE TABLE" in s and "gateways" in s for s in ctx.schema):
            raise RuntimeError("нет операторов свежей схемы")
        return {}
    monkeypatch.setattr(migrate, "STEPS", (migrate.Step(number=migrate.BASE + 1, since="5.0.1", title="DUMMY", run=rebuild),))
    got = ready.api.inspect(ready.blob(data), "a")
    assert got.plan.line == "same", "осмотр не довёл базу копии шагами схемы"


# ── сироты ───────────────────────────────────────────────────────────────────

def _old(p: Path) -> Path:
    t = time.time() - OLD_S
    os.utime(p, (t, t))
    return p


def test_the_sweep_removes_old_orphans_with_open_content_and_keeps_fresh_ones(b):
    stash = b.dir / _restore.STASH_DIR
    plan = stash / (_restore.PLAN_DIR + "DUMMY")
    plan.mkdir(parents=True)
    (plan / "bot.db").write_bytes(b"DUMMY")
    for p in (b.dir / ".snap-0123abcd.db", b.dir / ".snap-0123abcd.db-wal", b.dir / ".tmp-abc", stash / ".tmp-def"):
        p.write_bytes(b"DUMMY")
        _old(p)
    _old(plan)
    fresh = b.dir / ".snap-fedcba98.db"
    fresh.write_bytes(b"DUMMY")
    b.st.tick("backups.sweep")
    left = {p.name for p in b.dir.rglob("*")}
    assert not left & {".snap-0123abcd.db", ".snap-0123abcd.db-wal", ".tmp-abc", ".tmp-def", plan.name}, \
        f"сироты остались: {sorted(left)}"
    assert fresh.exists(), "уборка сняла снимок идущей копии"


def test_the_plan_folder_of_an_inspection_is_inside_the_copies_and_gone_after(ready, monkeypatch):
    data = copy_of(ready)
    seen: list[Path] = []
    modes: list[int] = []
    orig = merging.stepped_db

    def spy(db: bytes, folder: Path, schema: Any) -> Path:
        seen.append(folder)
        path = orig(db, folder, schema)
        modes.append(path.stat().st_mode & 0o777)
        return path
    monkeypatch.setattr(merging, "stepped_db", spy)
    ready.api.inspect(ready.blob(data), "a")
    stash = ready.dir / _restore.STASH_DIR
    assert seen and seen[0].parent == stash, f"каталог плана не в каталоге отложенных: {seen}"
    assert stash.stat().st_mode & 0o077 == 0, "каталог отложенных открыт не только владельцу"
    assert modes == [0o600], "открытая база копии читается не только владельцем"
    assert not seen[0].exists(), "каталог плана остался после осмотра"


# ── копия такта второй раз не отдаётся ───────────────────────────────────────

def test_a_monthly_copy_waiting_for_delivery_is_not_handed_again(ready):
    month_due(ready)
    ready.st.tick("backups.monthly")
    assert len(done(ready)) == 1
    names = set(ready.files())
    ready.st.tick("backups.catchup")
    ready.st.tick("backups.monthly")
    assert len(done(ready)) == 1, "копия, ждущая доставки, отдана вторым событием"
    assert set(ready.files()) == names, "снята новая копия, пока прежняя ждёт доставки"


def test_the_copy_events_are_issued_once_per_copy():
    raw = (Path(__file__).resolve().parents[3] / "awgbot/proto/events.toml").read_bytes()
    cat = tomllib.loads(raw.decode())
    for kind in ("evt_backup_done", "evt_backup_partial"):
        assert cat[kind].get("dedup") == "{at}", f"{kind}: та же копия ляжет в очередь второй строкой"


# ── итог восстановления одной фиксацией ──────────────────────────────────────

def _done_marker(b) -> Path:
    merge = RestoreMerge(line="same", empty=False, created_at="2026-01-10 09:00",
                         slots=[SlotPlan(slot=1, case="same", name="Gw1", link_if="awglink1")], lost=[])
    return b.marker("restore-done", RestoreReport(created_at="2026-01-10 09:00", merge=merge))


def test_a_crash_before_the_wait_is_written_keeps_the_marker(b):
    b.w.slots = [slot(1)]
    marker = _done_marker(b)

    class Broken(dict):
        """Каналы слотов: первое чтение — обрыв процесса посреди шага старта."""
        once = True

        def get(self, *a: Any) -> Any:
            if Broken.once:
                Broken.once = False
                raise RuntimeError("DUMMY: процесс оборвался")
            return super().get(*a)
    b.w.channels = Broken()
    with pytest.raises(RuntimeError):
        run_step(b)
    assert marker.exists(), "маркер итога снят до записи ожидания шлюзов"
    run_step(b)
    assert len(b.events.of("evt_backup_restore_done")) == 1
    assert b.api._ctx.store.get_json(WAIT).get("slots"), "ожидание шлюзов потеряно"


def test_traces_of_the_interface_left_by_a_previous_process_are_handed_on_start(b):
    (b.data / "restore-ui.json").write_bytes(UI_BYTES)
    run_step(b)
    assert b.w.ui_got == UI_BYTES and not (b.data / "restore-ui.json").exists()


# ── отпечаток и отказ службы хоста ───────────────────────────────────────────

@pytest.mark.parametrize("fp, ok", [("0123456789ab", True), ("0123456789AB", False), ("../../etc/pa", False),
                                    ("zzzzzzzzzzzz", False), ("0123456789a", False)])
def test_the_fingerprint_is_twelve_lowercase_hex(fp, ok):
    assert m.Fingerprint is Fingerprint
    assert SHAPES[Fingerprint](fp) is ok


def test_a_host_refusal_of_the_copy_is_a_nested_host(ready):
    ready.w.host.reset("files.export").refuse("files.export", "failed", why="read")
    with pytest.raises(ApiError) as e:
        ready.api.make()
    assert why(e) == ("failed", "host") and set(e.value.data) == {"why", "host"}
    assert {"op", "code", "why", "detail"} <= set(e.value.data["host"])


@pytest.mark.parametrize("prints, case", [({"awglink1": ""}, "unread"), ({"awglink1": "ffff 0000"}, "rekeyed"),
                                          ({}, "removed")])
def test_by_files_a_link_named_by_the_slots_is_present_even_unread(tmp_path, prints, case):
    """База сервера не читается — план по файлам: линк, названный слотами, есть; отпечаток не прочитан — «не узнать»."""
    assert _slot_case(tmp_path, prints, unreadable=True) == case


@pytest.mark.parametrize("name, data, kept", [("limit", {"why": "size"}, False), ("failed", {"why": "no_adapter"}, True)])
def test_traces_refused_for_good_are_dropped_and_a_temporary_refusal_keeps_them(b, name, data, kept):
    path = b.data / "restore-ui.json"
    path.write_bytes(UI_BYTES)
    b.w.telegram.reset("ui_put").refuse("ui_put", name, data)
    run_step(b)
    assert path.exists() is kept, "окончательный отказ оставил файл навсегда" if not kept else "временный отказ снял файл"


def test_a_marker_told_but_not_removed_is_not_told_again(b, monkeypatch):
    marker = b.marker("restore-failed", RestoreFailed(code="swap", detail="DUMMY"))
    unlink = Path.unlink

    def stuck(self: Path, *a: Any, **kw: Any) -> None:  # маркер не убрать: обрыв между фиксацией и снятием
        if self.name == marker.name:
            raise PermissionError("DUMMY")
        unlink(self, *a, **kw)
    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", stuck)
        run_step(b)
    assert marker.exists() and len(b.events.of("evt_backup_restore_failed")) == 1, \
        "событие о маркере не легло до его снятия"
    run_step(b)
    assert len(b.events.of("evt_backup_restore_failed")) == 1, "маркер, уже сказанный, сказан второй раз"
    assert not marker.exists()


def test_the_prints_read_the_links_once_not_per_slot(b):
    from awgbot.agent.backups import _prints
    b.w.slots = [slot(1), slot(2)]
    b.w.links[1] = link(1, keys="ab12 cd34")
    per_slot: list[Any] = []

    def one(slot_: Any) -> Any:
        per_slot.append(slot_)
        return link(int(slot_), keys="ab12 cd34")
    b.w.slots_api.reset("link").answer_with("link", one)
    got = _prints.current(b.api._ctx)
    assert per_slot == [], "отпечатки читают линк по слоту, а не все одним чтением"
    assert got["slots"]["1"]["link"] == "ab12 cd34" and got["slots"]["2"]["link"] == ""
