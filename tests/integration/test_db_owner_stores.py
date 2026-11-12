"""Слой базы — переходник к хранилищам модулей-владельцев таблиц: прежние имена `Database`
зовут хранилища, а запросы — там, тем же текстом.

Цена ошибки: выборка, переехавшая копией, а не тем же объектом, — экраны и тесты, берущие её
прежним именем (`_CLIENTS_V`), читают другой текст; два текста профиля с аккаунтом (у профилей
и у устройств) разъехались — держатель устройства показывается не тем аккаунтом, что сам
профиль; история, не записанная за хранилищем владельца, не чистится по сроку хранения или
чистится чужим; одна запись слоя базы разошлась по двум транзакциям — половина изменения
профиля без другой; хранилище пары, собранное заново на каждый вызов, — второй объект там, где
слой базы держит один.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices import store as devices_store
from awgbot.agent.subscription import store as subscription_store
from awgbot.agent.traffic import store as traffic_store
from awgbot.agent.users import store as users_store
from awgbot.infra.db import history as db_history
from awgbot.util import dbnames

pytestmark = pytest.mark.integration

OLD = "2001-01-01T00:00:00+03:00"
CUTOFF = "2002-01-01T00:00:00+03:00"


def test_the_previous_select_names_are_the_store_objects():
    from awgbot.infra import db as layer
    from awgbot.infra.db import schema
    assert schema._CLIENTS_V is users_store.CLIENTS_V
    assert schema._CLIENT_SELECT is users_store.CLIENT_SELECT is layer._CLIENT_SELECT
    assert schema._DEVICE_SELECT is devices_store.DEVICE_SELECT is layer._DEVICE_SELECT


def test_the_profile_view_is_one_text_in_both_stores():
    """Хранилищу устройств нельзя импортировать хранилище профилей — текст стоит в обоих,
    и он один и тот же: держатель и владелец устройства — тем же правилом основной привязки."""
    assert devices_store._PROFILE_V == users_store.CLIENTS_V
    assert devices_store._PROFILE_V in devices_store.DEVICE_SELECT
    assert users_store.CLIENTS_V in users_store.CLIENT_SELECT


def test_every_history_has_its_owner_store():
    """Чистка по сроку хранения снимает пачку хранилищем владельца истории — каждой из реестра."""
    assert set(db_history._HISTORY_STORE) == set(dbnames.HISTORY_TABLES)
    owned = {"_subs": subscription_store._HISTORIES, "_tstore": traffic_store._HISTORIES,
             "_devices": devices_store._HISTORIES, "_users": users_store._HISTORIES,
             "_blocks": frozenset({"client_block_histories"})}
    for table, attr in db_history._HISTORY_STORE.items():
        assert table in owned[attr], (table, attr)


@pytest.mark.parametrize("store_attr, table", [
    ("_subs", "client_quota_histories"), ("_tstore", "clients_histories"), ("_devices", "traffic_monthly"),
    ("_users", "devices_histories"), ("_blocks", "client_pause_histories"),
])
def test_a_store_refuses_a_history_of_another_owner(db, store_attr, table):
    with pytest.raises(ValueError):
        getattr(db, store_attr).history_purge(table, CUTOFF, 10)


def _client(db) -> int:
    return db.create_client("p", 3, "2026-01-01T00:00:00+03:00", "2026-02-01T00:00:00+03:00", "DUMMY-INVITE")


def test_purge_removes_old_rows_from_every_history_and_keeps_fresh_ones(db):
    con = db._connection()
    cid = _client(db)
    with db.transaction():
        for table in dbnames.HISTORY_TABLES:
            cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            row = {"archived_at": OLD}
            for c, v in (("client_id", cid), ("device_id", 1), ("month", "2001-01"), ("block_reason", 1),
                         ("close_reason", "x")):
                if c in cols:
                    row[c] = v
            names = ", ".join(row)
            con.execute(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))
            fresh = {**row, "archived_at": "2030-01-01T00:00:00+03:00"}
            con.execute(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' for _ in row)})", tuple(fresh.values()))
    removed = db.purge_histories(CUTOFF, batch_size=1)
    assert removed == {t: 1 for t in dbnames.HISTORY_TABLES}
    for table in dbnames.HISTORY_TABLES:
        assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1, table


def test_profile_fields_of_several_owners_are_one_commit(db):
    cid = _client(db)
    before = db.commits
    db.update_client_fields(cid, name="q", period_kind="month", traffic_limit=5, grace_used=1, pause_balance_days=2)
    assert db.commits == before + 1
    c = db.get_client(cid)
    assert (c.name, c.period_kind, c.traffic_limit) == ("q", "month", 5)
    row = db._connection().execute("SELECT grace_used FROM client_grace WHERE client_id = ?", (cid,)).fetchone()
    assert row[0] == 1, "ленивая строка отсрочки заведена хранилищем её владельца"


def test_a_failing_owner_write_rolls_back_the_others(db):
    """Записи разных владельцев — одна транзакция слоя базы: отказ последней снимает и первые."""
    cid = _client(db)
    with pytest.raises(Exception):
        db.update_client_fields(cid, name="z", traffic_limit=7, period_kind=object())
    c = db.get_client(cid)
    assert (c.name, c.traffic_limit) == ("p", 0)


def test_the_subscription_store_writes_only_its_rows(db):
    with pytest.raises(ValueError):
        db._subs.columns_put("clients", 1, {"name": "x"})


def test_the_traffic_store_writes_only_its_rows(db):
    with pytest.raises(ValueError):
        db._tstore.columns_put("devices", 1, {"name": "x"})


def test_the_identity_store_puts_only_what_a_binding_says(db):
    with pytest.raises(ValueError):
        db._ident.binding_put(1, {"subject": "DUMMY"})


def test_each_store_is_one_per_database(db):
    for attr in ("_users", "_devices", "_subs", "_tstore", "_slots", "_cohort", "_blocks", "_pair", "_ident"):
        assert getattr(db, attr) is getattr(db, attr), attr


def test_the_pair_store_is_a_store_over_the_kernel(db):
    from awgbot.agent.reserve.pair import store as pair_store
    assert isinstance(db._pair, pair_store.Store)
    assert db._pair.peer() is None and not db._pair.peer_present()
    db.reserve_peer_set(name="b", host="198.51.100.7", pair_if="awgp0", pair_port=51900, peer_port=51901,
                        pair_cidr="10.66.0.0/30", listener=True)
    assert db._pair.peer_present() and db.reserve_peer()["host"] == "198.51.100.7"


def test_slots_keep_one_preferred_and_the_order(db):
    did = db.create_device(db.get_service_client_id(), "gw", "DUMMY-PUB-1", "DUMMY-PSK", "10.8.1.2")
    other = db.create_device(db.get_service_client_id(), "gw2", "DUMMY-PUB-2", "DUMMY-PSK", "10.8.1.3")
    first = db.gateway_add(did, "awg-gw1", 51821, "10.77.1.0/30")
    second = db.gateway_add(other, "awg-gw2", 51822, "10.77.2.0/30", preferred=True)
    assert [g.id for g in db.gateways()] == [second.id, first.id]
    assert db.gateway_by_device(did).id == first.id
    db.gateway_set_preferred(None)
    assert not any(g.preferred for g in db.gateways())
