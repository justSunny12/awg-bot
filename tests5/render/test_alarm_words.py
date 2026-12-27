"""Слова тревог, чьи поля — коды: обвязка шлюза и VPN за ним, питание, отказ РФ-доступа, списки локальной сети, копия.

Цена ошибки: срочная тревога (и письмо через 15 минут) приходит записью Python или кодом вместо слов — администратор не
знает, что чинить; текст системы, единственное, что говорит причину, потерян; имя из файла или от шлюза ломает разметку,
и вместо предупреждения уходит запасная строка.
"""
from __future__ import annotations

import html
import re
from datetime import timedelta, timezone
from typing import get_args

import pytest

from awgbot.agent.gw.lan.model import RefreshWhy
from awgbot.agent.gw.model import NoteCode
from awgbot.core.link.model import LanFail
from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import backup, events, regional, service
from awgbot.render.gateway import doc, own
from awgbot.render.gateways import checknotes, checks
from awgbot.render.subscription import left_label
from awgbot.render.words import NAMELESS, name_of

TZ = timezone(timedelta(hours=3))
OS = "bad <line> & 3"
OS_SAID = html.escape(OS, quote=False)
ALARMS = [ev.evt_gateway_plumbing_broken, ev.evt_gateway_transit_broken]


def _shown(kind: str, fields: dict, variant: str = "", role: str = "admin") -> str:
    known = set(catalog()[kind].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(kind, variant, role)
    assert tmpl is not None, (kind, variant, role)
    return tmpl.marked(fields, TZ)


# ── обвязка и VPN за шлюзом ──────────────────────────────────────────────────
@pytest.mark.parametrize("kind", ALARMS)
@pytest.mark.parametrize("note", [n for n in get_args(NoteCode) if n != "unknown"])
def test_an_alarm_names_the_check_and_says_its_note_with_words(kind, note):
    got = _shown(kind, {"checks": [{"code": "chains", "note": note, "names": "gw_fwd, a<b", "number": 3}]})
    said = checknotes.note(own._Note(note, ("gw_fwd", "a<b"), 3))
    assert said and said in got and checks.name("chains") in got
    assert "{" not in got and "'" not in got and "a<b" not in got, got


def test_the_names_of_the_host_and_the_number_reach_the_admin():
    got = _shown(ALARMS[0], {"checks": [{"code": "chains", "note": "missing", "names": "gw_fwd, gw_nat"},
                                        {"code": "module", "note": "missing", "number": 2}, {"code": "unit"}]})
    for part in ("gw_fwd", "gw_nat", "2", checks.name("chains"), checks.name("module"), checks.name("unit")):
        assert part in got
    assert got.count(";") == 2


def test_a_check_of_a_newer_gateway_is_named_by_the_common_word():
    got = _shown(ALARMS[1], {"checks": [{"code": "brand_new", "note": "brand_new_note"}]})
    assert got.endswith(checks.OTHER) and "brand_new" not in got


def test_the_same_trouble_named_twice_is_said_once():
    one = {"code": "transit", "note": "failed", "names": "lan_port53, named, 192.0.2.10"}
    got = _shown(ALARMS[1], {"checks": [one, {**one, "code": "resolver"}]})
    assert got.count("192.0.2.10") == 1


@pytest.mark.parametrize("code", sorted(set(get_args(LanFail)) - {""}))
def test_a_refusal_of_the_local_network_is_said_with_words_and_once(code):
    """Обвязка и таблица называют одну причину: в тревоге она одна и словами, а не кодом."""
    checks_ = [{"code": c, "note": "failed", "names": code} for c in ("transit", "lan_table")]
    got = _shown(ALARMS[1], {"checks": checks_})
    said = html.escape(checknotes.lan_fail([code]), quote=False)
    assert said and got.count(said) == 1 and code not in got and ";" not in got


def test_lists_that_are_not_there_do_not_end_with_an_empty_list():
    got = _shown(ALARMS[1], {"checks": [{"code": "lists", "note": "missing"}]})
    assert checks.name("lists") in got and not got.rstrip().endswith(":")


# ── питание, списки, РФ-доступ, копия ────────────────────────────────────────
def test_low_power_is_said_with_words():
    got = _shown(ev.evt_health_power_low, {"flags": ["under_voltage", "throttled"]})
    assert checks.THROTTLE["under_voltage"] in got and checks.THROTTLE["throttled"] in got
    assert "under_voltage" not in got


def test_every_reason_of_the_lists_has_words_and_the_system_text_is_shown():
    assert set(own.LISTS_WHY) == set(get_args(RefreshWhy)) - {""}
    for why, said in own.LISTS_WHY.items():
        got = _shown(ev.evt_gateway_transit_lists_failed, {"reason": why, "os": OS})
        assert said in got and OS_SAID in got and OS not in got


@pytest.mark.parametrize("op", [*regional.INFRA_OPS, "route.new_op"])
def test_the_refused_plumbing_of_the_access_says_what_and_why(op):
    fields = {"op": op, "reason": "failed"}
    got = _shown(ev.evt_regionalRouting_apply_failed, {**fields, "os": OS})
    assert regional.INFRA_OPS.get(op, regional.INFRA_ANY) in got and OS_SAID in got
    assert op not in got and "failed" not in got
    bare = _shown(ev.evt_regionalRouting_apply_failed, fields)
    assert "\n\n\n" not in bare and "None" not in bare


def test_the_operations_with_words_are_operations_of_the_host_service():
    from awgbot.core.route.api import Api
    assert {op.partition(".")[2] for op in regional.INFRA_OPS} <= set(vars(Api))
    assert all(op.startswith("route.") for op in regional.INFRA_OPS)


def test_a_copy_not_taken_names_the_file():
    got = _shown(ev.evt_backup_refused, {"reason": "host", "os": OS})
    assert OS_SAID in got and got.startswith(backup.refused_text()) and "host" not in got
    assert _shown(ev.evt_backup_refused, {"reason": "host"}) == backup.refused_text()


# ── чужой текст и длина ──────────────────────────────────────────────────────
def test_the_label_of_a_threshold_from_the_file_does_not_break_the_markup():
    kinds = [(k, v, r) for (k, v, r) in _subscription_soon()]
    assert kinds
    for kind, variant, role in kinds:
        fields = {"left": 7200, "label": "<2 h", "profile": {"id": 3, "name": "Ann"}, "slot": None, "device": None}
        known = set(catalog()[kind].resolved(variant).fields)
        got = _shown(kind, {k: v for k, v in fields.items() if k in known and v is not None}, variant, role)
        assert "&lt;2 h" in got and "<2 h" not in got
        assert left_label(120) not in got


def _subscription_soon():
    kind = ev.evt_subscription_expires_soon
    for role in ("admin", "user"):
        if events.find(kind, "plain", role) is not None:
            yield kind, "plain", role


def test_the_section_of_an_unknown_name_is_escaped():
    got = doc.names(["<a href=x>y</a>"])
    assert "<" not in got and "&lt;a href=x&gt;" in got


def test_many_refused_values_fit_the_message_and_the_rest_is_counted():
    items = [{"file": "agent/updates.yaml", "key": f"updates.key_{i:02d}", "why": "range", "value": "9" * 60}
             for i in range(service.FLAWS_SHOWN + 40)]
    got = _shown(ev.evt_service_settings_refused, {"items": items}, "start")
    lines = got.split("\n")
    assert len(re.sub(r"<[^>]+>", "", got).encode("utf-16-le")) // 2 <= 4096
    assert len(lines) == service.FLAWS_SHOWN + 2 and "40" in lines[-1]
    few = _shown(ev.evt_service_settings_refused, {"items": items[:service.FLAWS_SHOWN]}, "start")
    assert len(few.split("\n")) == service.FLAWS_SHOWN + 1


def test_a_record_without_a_name_is_called_so():
    assert name_of({"id": 3, "name": ""}) == NAMELESS and name_of({"id": 3, "name": "Ann"}) == "Ann"
    assert name_of(None) == ""
