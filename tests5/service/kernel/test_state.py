"""Шов состояния (`kernel/state.py`): таблица «ключ → строка» одного модуля-владельца.

Цена ошибки: модуль, который знает строку чужого ключа, читает и переписывает чужое состояние (отметка
«сказано» одного модуля гасит уведомление другого); ключ без владельца в реестре не едет в копию и
реплику и не попадает ни в чей перечень; ключ, который едет второму серверу, пишется транзакцией
«счётчики» — пакет реплики его не замечает.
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


def test_outside_a_transaction_the_write_is_its_owners_and_its_kind_follows_the_replica(k):
    """Ключ, который едет второму серверу (`replica = "in"`), — «данные»; прочие — «счётчики»."""
    got: list[Commit] = []
    k.on_commit(got.append)
    health(k).put("host_metrics", "x")
    resolver = State(k, "st_resolver", owner="resolver", strict=True)
    resolver.put("private_dns_decision", "on")
    resolver.put("resolver_alerted", "1")
    assert [(c.kind, c.owners) for c in got] == [
        (COUNTERS, frozenset({"health"})), (DATA, frozenset({"resolver"})), (COUNTERS, frozenset({"resolver"}))]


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
