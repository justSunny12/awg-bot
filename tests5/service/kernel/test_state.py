"""Шов состояния (`kernel/state.py`): таблица «ключ → строка» одного модуля-владельца.

Цена ошибки: модуль, который знает строку чужого ключа, читает и переписывает чужое состояние (отметка
«сказано» одного модуля гасит уведомление другого); ключ без владельца в реестре не едет в копию и
не попадает ни в чей перечень; ключ-данные, записанный транзакцией «счётчики», не будит такты, которые
ждут изменений его владельца.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.kernel.db import COUNTERS, DATA, Commit
from awgbot.agent.kernel.state import ForeignKeyError, State, UnownedKeyError
from tests5.kit import FakeClock, kernel_db


@pytest.fixture
def k(tmp_path):
    kernel = kernel_db(tmp_path / "a.db")
    yield kernel
    kernel.close()


def health(k, strict: bool = True) -> State:
    return State(k, "st_health", owner="health", strict=strict)


def test_own_keys_are_written_and_read(k):
    st = health(k)
    assert st.get("host_metrics") is None and not st.has("host_metrics")
    assert st.put("host_metrics", "cpu=3") is True
    assert st.get("host_metrics") == "cpu=3" and st.has("host_metrics")
    assert st.put("host_metrics", "cpu=3", skip_same=True) is False, "то же значение записано заново"
    assert st.change("host_boot_id", "DUMMY") is False, "change завёл ключ, которого не было"
    st.delete("host_metrics")
    assert st.get("host_metrics") is None


def test_add_is_a_lot_first_comes_wins(k):
    st = health(k)
    st.add("host_boot_id", "a")
    with pytest.raises(sqlite3.IntegrityError):
        st.add("host_boot_id", "b")
    assert st.get("host_boot_id") == "a"


def test_keys_of_a_family_are_selected_and_dropped_by_their_start(k):
    st = health(k)
    st.put("res_hi_cpu", "1")
    st.put("res_hi_ram", "2")
    st.put("res_lo_cpu", "3")
    assert st.select("res_hi_") == {"res_hi_cpu": "1", "res_hi_ram": "2"}
    st.delete_prefix("res_hi_")
    assert st.select("res_hi_") == {} and st.get("res_lo_cpu") == "3"


@pytest.mark.parametrize("strict", [True, False])
def test_a_key_of_another_table_is_refused_always(k, strict):
    """Чужое состояние не прочтёт и не запишет никто — и вне строгого режима."""
    st = health(k, strict=strict)
    with pytest.raises(ForeignKeyError) as e:
        st.put("db_line", "x")
    assert (e.value.key, e.value.table) == ("db_line", "st_health")
    with pytest.raises(ForeignKeyError):
        st.get("private_dns_decision")


def test_a_key_without_an_owner_is_refused_in_strict_mode(k):
    with pytest.raises(UnownedKeyError) as e:
        health(k).put("zz_not_registered", "x")
    assert e.value.key == "zz_not_registered"


def test_outside_a_transaction_the_write_is_its_owners_and_its_kind_follows_the_data_mark(k):
    """Ключ-данные записи реестра (`data = [...]`) — «данные»; прочие — «счётчики»."""
    got: list[Commit] = []
    k.on_commit(got.append)
    health(k).put("host_metrics", "x")
    resolver = State(k, "st_resolver", owner="resolver", strict=True)
    resolver.put("private_dns_decision", "on")
    resolver.put("resolver_alerted", "1")
    assert [(c.kind, c.owners) for c in got] == [
        (COUNTERS, frozenset({"health"})), (DATA, frozenset({"resolver"})), (COUNTERS, frozenset({"resolver"}))]


def test_inside_a_callers_transaction_the_kind_follows_the_data_mark_as_well(k):
    """Вид записи ключа — по реестру, в чьей бы транзакции она ни шла; ключ-данные делает данными и
    транзакцию со счётчиками, и рамку счётчиков вокруг себя."""
    got: list[Commit] = []
    k.on_commit(got.append)
    resolver = State(k, "st_resolver", owner="resolver", strict=True)
    with k.tx():
        health(k).put("host_metrics", "y")
    with k.tx():
        resolver.put("private_dns_decision", "off")
    with k.tx():
        resolver.put("resolver_alerted", "0")
    with k.tx():
        resolver.put("resolver_alerted", "1")
        resolver.put("private_dns_decision", "on")
    with k.tx(counters=True):
        resolver.put("private_dns_decision", "off")
    assert [c.kind for c in got] == [COUNTERS, DATA, COUNTERS, DATA, DATA]


def test_a_counters_key_in_a_callers_transaction_is_counters_whatever_its_shape(k):
    """Одна запись, две, замок записи с первой строки — вид один."""
    got: list[Commit] = []
    k.on_commit(got.append)
    st = health(k)
    with k.tx(owner="health"):
        st.put("host_metrics", "a")
    with k.tx(owner="health"):
        st.put("host_metrics", "b")
        st.put("host_metrics", "c")
    with k.tx(immediate=True, owner="health"):
        st.put("host_metrics", "d")
    assert [c.kind for c in got] == [COUNTERS, COUNTERS, COUNTERS], "вид ключа-счётчика зависит от формы транзакции"


def test_inside_a_transaction_the_write_belongs_to_it(k):
    got: list[Commit] = []
    k.on_commit(got.append)
    with pytest.raises(ValueError):
        with k.tx(owner="health"):
            health(k).put("host_metrics", "x")
            raise ValueError("DUMMY")
    assert health(k).get("host_metrics") is None and got == [], "шов закоммитил сам внутри чужой транзакции"


def test_the_time_of_a_write_is_by_the_clock_given_to_the_seam(k):
    """Время записи ключа — по часам модуля (стоят у теста и стенда), а не по настоящим."""
    clock = FakeClock()
    st = State(k, "st_health", owner="health", strict=True, clock=clock.clock)

    def at() -> str:
        return str(k.conn().execute("SELECT updated_at FROM st_health WHERE key = 'host_metrics'").fetchone()[0])

    st.put("host_metrics", "cpu=3")
    assert at() == clock.moment(), "время записи — не по часам модуля"
    clock.shift(minutes=5)
    st.change("host_metrics", "cpu=4")
    assert at() == clock.moment()


def test_strip_out_passes_tables_the_base_does_not_have_and_clears_the_rest(tmp_path):
    """Снимок базы роли без модуля: таблиц модуля нет — мимо, без отказа; что не идёт в копию — снято,
    прочее — на месте."""
    from awgbot.agent.kernel import state
    from awgbot.proto import owners

    reg = owners.load()
    prefixed = {t.name for p in reg.state_prefixes(backup="out") for t in state._tables_of_prefix(p)}
    gone = next(t.name for t in state.tables() if t.name not in prefixed and t.name != "st_backups")
    con = sqlite3.connect(tmp_path / "copy.db")
    for t in state.tables():
        if t.name != gone:
            con.execute(f"CREATE TABLE {t.name} (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
    out_tables = reg.tables(backup="out")
    con.execute(f"CREATE TABLE {out_tables[0]} (x INTEGER)")
    con.execute(f"INSERT INTO {out_tables[0]} VALUES (1)")
    state.put(con, "backup_prints", "{}")
    state.put(con, "db_line", "line-1")
    state.strip_out(con)
    assert state.get(con, "backup_prints") is None, "ключ, который в копию не идёт, остался"
    assert state.get(con, "db_line") == "line-1"
    assert con.execute(f"SELECT COUNT(*) FROM {out_tables[0]}").fetchone()[0] == 0
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert gone not in have and not set(out_tables[1:]) & have
    con.close()
