"""Имена ключей состояния 4.2.0: у каждого непустого ключа базы ровно одна форма, прочее — названная находка.

Опись сверяется с именами, снятыми с кода тега (`db420/state_keys.txt`) и с живых хостов (`live_state_keys.txt`). Цена
ошибки: ключ, принятый за соседний, переехал бы чужим значением; не узнанный и не названный — пропал бы молча.
"""
from __future__ import annotations

import re

import pytest

from awgbot.upgrade42 import check
from awgbot.upgrade42.catalog.legacy import LEGACY
from awgbot.upgrade42.catalog.state import FORMS, parse
from awgbot.upgrade42.errors import SourceError
from awgbot.upgrade42.source import state
from awgbot.upgrade42.source.db import Base
from tests5.kit.arch import ROOT, data_lines
from tests5.upgrade42.conftest import DB420, SETS, role_of

ROLES = {"main": {"server"}, "gateway": {"gateway"}, "обе": {"server", "gateway"}}
PUT = "INSERT OR REPLACE INTO server_state (key, value) VALUES ('{}', '{}')"


def _listed(path) -> list[tuple[str, set[str]]]:
    out = []
    for line in data_lines(path):
        name, role = line.split()
        out.append((name, ROLES[role.strip("()")]))
    return out


TAG = _listed(DB420 / "state_keys.txt")
# съёмка заменила цифры в именах на N: у серии I1 и у второй беды источника это цифра имени, а не номер
LIVE = [(name.replace("rt_src_badN", "rt_src_bad2").replace("gwlink_iN_", "gwlink_i1_").replace("<h>", "0f1e2d3c4b5a")
         .replace("N", "2"), roles) for name, roles in _listed(ROOT / "tests5" / "fixtures" / "live_state_keys.txt")]


def _read(path) -> state.State:
    with Base(path) as base:
        return state.read(base)


def _findings(path, role="server") -> list[str]:
    with Base(path) as base:
        return [str(f) for f in check.unknown(base, role)]


# ── опись ───────────────────────────────────────────────────────────────────

def test_every_key_of_the_release_has_a_form_of_its_role():
    bad = [n for n, roles in TAG if (got := parse(n)) is None or got.form.legacy or not roles <= got.form.roles]
    assert not bad


def test_the_list_names_nothing_the_release_does_not_write():
    assert {f.name for f in FORMS.values() if not f.legacy} == {parse(n).form.name for n, _ in TAG}


def test_every_key_of_the_live_hosts_has_a_form_of_its_role():
    bad = [n for n, roles in LIVE if (got := parse(n)) is None or not roles <= got.form.roles]
    assert not bad


def test_traces_of_older_releases_are_those_seen_on_the_live_hosts_and_not_written_by_the_release():
    seen = {got.form.name: set(roles) for n, roles in LIVE if (got := parse(n)).form.legacy}
    assert seen == {name: set(roles) for name, roles in LEGACY.items()}


@pytest.mark.parametrize("key, form, params", [
    ("gwlink_snap_2", "gwlink_snap_<N>", {"N": "2"}),
    ("gwlink_snap_at_12", "gwlink_snap_at_<N>", {"N": "12"}),
    ("gwcfg_gen", "gwcfg_gen", {}),
    ("gwcfg_gen_30", "gwcfg_gen_<N>", {"N": "30"}),
    ("gw_bundle_issued_at", "gw_bundle_issued_at", {}),
    ("gw_bundle_issued_at_3", "gw_bundle_issued_at_<N>", {"N": "3"}),
    ("routing_gw_29_announced", "routing_gw_<N>_announced", {"N": "29"}),
    ("routing_gw_ping_2", "routing_gw_ping_<N>", {"N": "2"}),
    ("rt_src_bad:0f1e2d3c4b5a", "rt_src_bad:<fp>", {"fp": "0f1e2d3c4b5a"}),
    ("rt_src_bad2:0f1e2d3c4b5a", "rt_src_bad2:<fp>", {"fp": "0f1e2d3c4b5a"}),
    ("list_snap:m:-100:7", "list_snap:m:<chat>:<mid>", {"chat": "-100", "mid": "7"}),
    ("gwst_hi_disk", "gwst_hi_<r>", {"r": "disk"}),
    ("gwst_hi_power", "gwst_hi_<s>", {"s": "power"}),
])
def test_a_name_is_read_with_its_parameters(key, form, params):
    got = parse(key)
    assert got and (got.form.name, got.params) == (form, params)


@pytest.mark.parametrize("key", [
    "", "zz", "db_line\n", "xdb_line", "db_line2", "DB_LINE",
    "gwlink_snap_", "gwlink_snap_0", "gwlink_snap_02", "gwlink_snap_2x", "gwlink_snap_2\n", "gwlink_snap_<N>",
    "gwlink_snap_٣", "gwlink_snap_2٣", "gwlink-snap_2", "gwlink_snap_next_2",
    "rt_src_bad3:0f1e2d3c4b5a", "rt_src_bad2:0f1e2d3c4b5", "rt_src_bad2:0F1E2D3C4B5A", "rt_src_bad:", "rt_src_bad2",
    "res_hi_net", "gwst_hi_wan", "nav_history:", "nav_history:a", "list_snap:SHORT", "rsv_new", "update_waits",
])
def test_a_name_that_only_looks_like_a_known_one_is_unknown(key):
    assert parse(key) is None


def test_two_forms_for_one_name_are_an_error_of_the_list(monkeypatch):
    from awgbot.upgrade42.catalog import state as listed
    monkeypatch.setattr(listed, "_PATTERNS", (*listed._PATTERNS, (FORMS["db_line"], re.compile("gwkeep_.*"))))
    with pytest.raises(RuntimeError):
        parse("gwkeep_2")


# ── чтение базы ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_every_key_of_an_installation_is_read_once(base420, name):
    path = base420(name)
    with Base(path) as base:
        rows = {r["key"]: r["value"] for r in base.rows("server_state", ("key", "value"))}
    got = _read(path)
    assert {k.name: k.value for k in got.keys} == {k: v for k, v in rows.items() if v}
    assert got.unknown == () and got.empty == sum(not v for v in rows.values())
    assert all(role_of(name) in k.form.roles and not k.form.legacy for k in got.keys)


def test_an_empty_value_is_no_key_whatever_its_name(base420, edit):
    path = base420("clean")
    was = _read(path)
    edit(path, PUT.format("zz_unknown", ""), PUT.format("email_login", ""))
    got = _read(path)
    assert (got.keys, got.unknown, got.empty) == (was.keys, (), was.empty + 2)
    assert _findings(path) == []


def test_zero_and_a_space_are_values(base420, edit):
    path = base420("clean")
    edit(path, PUT.format("rf_acct_gen", "0"), PUT.format("email_login", " "))
    got = _read(path)
    assert [k.value for k in got.of("rf_acct_gen")] == ["0"] and [k.value for k in got.of("email_login")] == [" "]


def test_keys_of_one_form_come_together(base420):
    got = _read(base420("gateways"))
    assert [k.params["N"] for k in got.of("gwlink_snap_<N>")] == ["1", "2"]
    assert not list(got.of("gwlink_snap_2"))


def test_an_unknown_key_is_a_finding_with_its_name_and_no_value(base420, edit):
    for role, name in (("server", "clean"), ("gateway", "gateway_host")):
        path = base420(name)
        edit(path, PUT.format("zz_b", "DUMMYSECRET"), PUT.format("zz_a", "DUMMYSECRET"), "CREATE VIEW v AS SELECT 1")
        assert _findings(path, role) == ["object:view:v", "key:zz_a", "key:zz_b"]


def test_a_key_of_the_other_role_and_a_trace_of_an_old_release_are_not_findings(base420, edit):
    path = base420("clean")
    edit(path, PUT.format("gw_traffic", "{}"), PUT.format("rt_link_avail", "1"))
    assert _findings(path) == []
    roles = {k.name: (set(k.form.roles), k.form.legacy) for k in _read(path).keys}
    assert roles["gw_traffic"] == ({"gateway"}, False) and roles["rt_link_avail"] == ({"server"}, True)


def test_a_base_without_state_is_refused_by_its_form(base420, edit):
    path = base420("clean")
    edit(path, "DROP TABLE server_state")
    assert _findings(path) == ["missing:server_state"]


@pytest.mark.parametrize("sql", ["INSERT INTO server_state (key, value) VALUES (NULL, '1')",
                                 "INSERT INTO server_state (key, value) VALUES ('email_login', X'00FF')"])
def test_a_row_that_is_not_text_is_a_refusal(base420, edit, sql):
    path = base420("clean")
    edit(path, sql)
    with pytest.raises(SourceError):
        _read(path)


def test_a_value_is_not_shown_by_accident(base420):
    got = _read(base420("users"))
    secret = next(got.of("backup_passphrase"))
    assert secret.value and secret.value not in repr(secret) + repr(got)
