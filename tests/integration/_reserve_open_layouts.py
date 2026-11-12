"""Раскладки двух хранилищ к открытию гостя по журналу (util/rsvjrn/opener.py): хранилище журнала
основы у резерва и журнал гостя на диске — каждая готовой функцией на стенде двух баз
(tests/integration/_reserve_jrn_duo.py), и сборка «как без правила эпох» — для сверки.

Обозначения в описаниях: F — номер, на котором гость открылся (последний у резерва), E — эпоха
гостя. Номера и эпохи раскладок — те, что дают правки ниже (снимок по 6, «Иван» — 7…12).
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.util.rsvjrn import event, opener
from awgbot.util.rsvjrn.segments import Store
from awgbot.util.rsvpkg import seal
from tests import jrnequiv
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import JCAPS, checked

_START, _FUTURE = "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00"


# ── правки и взгляды ────────────────────────────────────────────────────────

def gcreate(duo, name: str) -> None:
    """Правка гостя: новый профиль — несколько событий решений."""
    with duo.as_guest():
        duo.gdb.create_client(name, 1, _START, _FUTURE, f"INV-DUMMY-{name}")


def names(db) -> list[str]:
    return sorted(c.name for c in db.list_clients())


def disk(duo) -> list[tuple[int, int]]:
    """(эпоха, номер) записей журнала гостя, как их читает правило чтения."""
    st = Store(duo.tmp / "gvar" / "jrn", epoch_cut=True)
    return [(event.head(r).e, event.head(r).n) for r in st.events()]


def disk_raw(duo) -> list[tuple[int, int]]:
    """Все записи журнала гостя на диске, и отрезанные правилом чтения."""
    st = Store(duo.tmp / "gvar" / "jrn", epoch_cut=True)
    return sorted((event.head(r).e, event.head(r).n) for _e, _f, p in st._segments() for r in st._read(p))


def orphans(db) -> list[tuple]:
    """Строки, чьего профиля или устройства в базе нет (правки, легшие на чужие номера)."""
    conn = db._connection()
    out = []
    for table, col, parent in (("client_subscription", "client_id", "clients"), ("client_quota", "client_id", "clients"),
                               ("devices", "client_id", "clients"), ("device_traffic", "device_id", "devices")):
        out += [(table, r[0]) for r in conn.execute(
            f"SELECT {col} FROM {table} WHERE {col} NOT IN (SELECT id FROM {parent})")]
    return out


def to_keep(duo, after: int, epoch: int) -> list[tuple]:
    """События основы эпохи epoch после after — резерву его приёмом (`jev`); действия резерва."""
    evs = duo.a.db.jrn_events_after(after, 1000, epoch=epoch)
    recs = [event.seal_event(duo.a.reserve_k(), duo.line, ev) for ev in evs]
    body = checked("jev", {"line": duo.line, "e": epoch, "from": evs[0].i, "n": len(recs),
                           "blob": b"".join(recs).hex()})
    return duo.b.reserve_jrn_in("jev", body)


def reopen(duo) -> opener.Opened:
    """Резерв перезагрузился: база гостя собирается заново процессом открытия."""
    duo.gdb.close()
    return duo.open_guest(button=False)


def follow(duo) -> None:
    """Основа вернулась и следует за гостем (st резерва с эпохой и точкой гостя)."""
    with duo.as_guest():
        gm = duo.gdb.jrn_meta()
    duo.b.reserve_guest_jrn_seen({"e": gm["epoch"], "fork": gm["fork_i"]})
    kv = duo.b.reserve_keep_view()
    kv.update(guest_e=gm["epoch"], guest_fork=gm["fork_i"])
    rm.go_away(duo.a, kind="dead")
    rm.st_in(duo.a, caps=JCAPS, jrn={"keep": kv}, **{"in": "serving"})
    duo.a.reserve_epoch_sync()


def rounds(duo, n: int = 3) -> list[tuple]:
    """Такты гостя до основы и обратно; всё, что ответила основа."""
    at_a: list[tuple] = []
    for _ in range(n):
        with duo.as_guest():
            msgs = duo.g.guest_jrn_tick()
        got = duo.b_to_a(duo.guest_to_b(msgs))
        at_a += got
        duo.b_to_guest(duo.a_to_b(got))
    return at_a


def interleaved(duo) -> dict:
    """Раскладка «поштучно»: после снимка (номер S, эпоха m) у резерва события основы эпохи m + 1
    S+1…S+5 (писала, не зная о госте), за ними — эпохи m + 3 S+6…S+10; у гостя на диске — его эпоха
    m + 2 S+1…S+8. Правки — имя одного профиля (каждое событие ставит своё). Хранилища — записью,
    как у резерва, принявшего их прежде (приём такие события теперь отвергает)."""
    from awgbot.util.rsvjrn.apply import Event
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.tick()
    built = duo.snapshot()
    snap_i, m = int(built["jrn"]["i"]), int(built["jrn"]["e"])
    k = duo.a.reserve_k()

    def ev(e: int, i: int) -> Event:
        return Event(i=i, e=e, t="clients", op="U", k={"id": cid}, c={"name": f"Имя-{e}-{i}"}, o={"name": "Иван"},
                     at="2026-11-10T10:00:00.000+00:00")
    duo.b_keep.append_events([event.seal_event(k, duo.line, ev(m + 1, i)) for i in range(snap_i + 1, snap_i + 6)])
    duo.b_keep.append_events([event.seal_event(k, duo.line, ev(m + 3, i)) for i in range(snap_i + 6, snap_i + 11)])
    guest = Store(duo.tmp / "gvar" / "jrn", epoch_cut=True)
    guest.append_events([event.seal_event(k, duo.line, ev(m + 2, i)) for i in range(snap_i + 1, snap_i + 9)])
    return {"cid": cid, "S": snap_i, "m": m}


# ── сборка «как без правила эпох» ───────────────────────────────────────────

def _no_rule(mine, k, line, snap_i, snap_e, base_ev, moved=None):
    """Разбиение, при котором открытие идёт прежним путём: история — все события основы, хвоста нет."""
    return opener._Split(base_ev, 0, None, 0, 0, [])


def build_raw(duo, monkeypatch, name: str, *, rule: bool = True) -> tuple[str, opener.Opened]:
    """Та же сборка, что у `duo.open_guest`, — в отдельную базу, которую никто потом не открывал;
    `rule=False` — без правила эпох."""
    from awgbot.domain.services.reserve.package import guest_pkg_path
    with open(guest_pkg_path(), "rb") as f:
        blob = f.read()
    parts = seal.open_parts(blob, duo.a.reserve_k())
    path = str(duo.tmp / name)
    with open(path, "wb") as f:
        seal.open_blob(blob, duo.a.reserve_k()).write_to(f)
    with monkeypatch.context() as m:
        if not rule:
            m.setattr(opener, "_split", _no_rule)
        res = opener.build(path, duo.a.reserve_k(), parts["jrn"], duo.b_keep.path, duo.tmp / "gvar" / "jrn", button=False)
    return path, res


_JRN = ("SELECT epoch, holder, role, capture, applied, acked, fork_i, why, cnt_bn, cnt_ack FROM jrn_meta",
        "SELECT i, e, t, op, k, c, o, at FROM jrn_events ORDER BY i",
        "SELECT i, e, t, op, k, c, o, at, state FROM jrn_tail ORDER BY i",
        "SELECT host, s FROM jrn_seen ORDER BY host",
        "SELECT seq FROM sqlite_sequence WHERE name = 'jrn_events'")


def unchanged(duo, monkeypatch) -> opener.Opened:
    """Открытие из нынешних хранилищ — то же, что без правила эпох: данные, строка эпохи, журнал,
    счётчик номеров, отметки и числа (новые числа — нули). Обе базы — сырые, до открытия гостем."""
    now_path, res = build_raw(duo, monkeypatch, "now.db")
    before_path, before = build_raw(duo, monkeypatch, "before.db", rule=False)
    same_numbers(res, before)
    got, con = sqlite3.connect(now_path), sqlite3.connect(before_path)
    try:
        assert jrnequiv.diff(con, got) == [], "данные базы гостя — не те, что открылись бы прежде"
        for sql in _JRN:
            assert got.execute(sql).fetchall() == con.execute(sql).fetchall(), f"другое: {sql}"
        assert got.execute("SELECT COUNT(*) FROM jrn_tail").fetchone()[0] == 0
        state = "SELECT key, value FROM {} WHERE key IN ('rsv_tail', 'db_line', 'last_monthly_reset') ORDER BY key"
        tables = [r[0] for r in got.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'st_%'")]
        for t in tables:
            assert got.execute(state.format(t)).fetchall() == con.execute(state.format(t)).fetchall(), t
    finally:
        got.close()
        con.close()
    return res


def same_numbers(res: opener.Opened, before: opener.Opened) -> None:
    for f in ("epoch", "role", "fork", "events", "guest_events", "counts", "lost", "gap", "gap_n"):
        assert getattr(res, f) == getattr(before, f), f"{f}: {getattr(res, f)} ≠ {getattr(before, f)}"
    assert (res.guest_tail, res.base_tail, res.guest_gap_n) == (0, 0, 0), res


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    from awgbot.infra import awg
    from tests.integration._reserve_jrn_duo import Duo
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()
