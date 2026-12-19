"""Опись таблиц 4.2.0 и незнакомое в базе: перенос начинают, только когда программа знает в базе всё.

Опись сверяется с базами, которые создал код тега (`tests5/fixtures/db420`), и со схемами живых хостов. Цена ошибки:
таблица или колонка, которой программа не знает, пропала бы без слова; строки людей на шлюзе — тоже.
"""
from __future__ import annotations

import pytest

from awgbot.upgrade42 import check
from awgbot.upgrade42.catalog import tables
from awgbot.upgrade42.source.db import Base
from tests5.upgrade42.conftest import DB420, SETS, build, role_of


def _unknown(path, role="server") -> list[str]:
    with Base(path) as base:
        return [str(f) for f in check.unknown(base, role)]


@pytest.mark.parametrize("name", SETS)
def test_a_base_made_by_the_release_is_known_whole(base420, name):
    assert _unknown(base420(name), role_of(name)) == []


@pytest.mark.parametrize("live, role", [("live_schema_main.sql", "server"), ("live_schema_gateway.sql", "gateway")])
def test_a_base_of_a_live_host_is_known_whole(tmp_path, live, role):
    """Порядок колонок у живых баз свой: их добавляли по ходу выпусков."""
    assert _unknown(build(tmp_path / "bot.db", (DB420 / live).read_text(encoding="utf-8")), role) == []


def test_the_list_names_nothing_the_release_does_not_make(base420):
    with Base(base420("clean")) as base:
        assert base.shape().tables == tables.COLUMNS


@pytest.mark.parametrize("sql, found", [
    ("CREATE TABLE t_x (a)", "table:t_x"),
    ('CREATE TABLE "Clients2" (a)', "table:Clients2"),
    ("ALTER TABLE clients ADD COLUMN x TEXT", "column:clients.x"),
    ("ALTER TABLE gateways ADD COLUMN g TEXT GENERATED ALWAYS AS (label) VIRTUAL", "column:gateways.g"),
    ("ALTER TABLE device_traffic DROP COLUMN missing_count", "missing:device_traffic.missing_count"),
    ("DROP TABLE jrn_seen", "missing:jrn_seen"),
    ("CREATE VIEW v AS SELECT 1", "object:view:v"),
    ("CREATE TRIGGER tr AFTER DELETE ON clients BEGIN SELECT 1; END", "object:trigger:tr"),
])
def test_each_unknown_form_is_named(base420, edit, sql, found):
    for role in ("server", "gateway"):
        path = base420("gateway_host")
        edit(path, sql)
        assert _unknown(path, role) == [found]


def test_findings_go_by_kind_and_then_by_name(base420, edit):
    path = base420("clean")
    edit(path, "CREATE VIEW a AS SELECT 1", "CREATE TABLE z (a)", "CREATE TABLE b (a)", "DROP TABLE jrn_seen",
         "ALTER TABLE clients ADD COLUMN x TEXT")
    assert _unknown(path) == ["table:b", "table:z", "column:clients.x", "missing:jrn_seen", "object:view:a"]


ONE = "INSERT INTO clients (name, is_service, created_at) VALUES ('n', {}, 't')"


@pytest.mark.parametrize("sql, found", [
    (ONE.format(0), "clients"),
    (ONE.format(1), "clients"),                                           # служебный профиль — один
    ("INSERT INTO client_quota (client_id) VALUES (77)", "client_quota"),
    ("INSERT INTO client_subscription (client_id) VALUES (77)", "client_subscription"),
    ("INSERT INTO client_pause (client_id) SELECT id FROM clients", "client_pause"),
    ("INSERT INTO client_routing_domains (client_id, domain, added_at) VALUES (1, 'd', 't')", "client_routing_domains"),
    ("INSERT INTO traffic_monthly (device_id, month, archived_at) VALUES (1, 'm', 't')", "traffic_monthly"),
])
def test_rows_of_people_on_a_gateway_are_unknown(base420, edit, sql, found):
    path = base420("gateway_host")
    edit(path, sql)
    assert _unknown(path, "gateway") == [f"rows:{found}"]
    assert _unknown(path, "server") == []


def test_own_rows_of_a_gateway_are_not_rows_of_people(base420, edit):
    path = base420("gateway_host")
    edit(path, "INSERT INTO ui_state (chat_id) VALUES (5)", "INSERT INTO server_state (key, value) VALUES ('zz', '')")
    assert _unknown(path, "gateway") == []


def test_a_gateway_base_of_another_form_is_refused_without_reading_rows(base420, edit):
    path = base420("gateway_host")
    edit(path, "DROP TABLE client_quota")
    assert _unknown(path, "gateway") == ["missing:client_quota"]
