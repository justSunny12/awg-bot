"""Шаблоны событий со словами прежнего выпуска: ход подключения шлюза, ход
обновления сервера AWG и шлюзов, копия через шлюз, новый интерфейс стал основным.

Цена ошибки: событие, которое агент выпускает, доходит до человека запасной строкой с именем события
вместо прежних слов; слово подменено (не та фраза хода, не тот итог); новый интерфейс обещает
перезапуск, который уже прошёл; у причины неудачи обновления нет слов — человек видит код.
"""
from __future__ import annotations

import re
from datetime import timedelta, timezone
from typing import get_args

import pytest

from awgbot.agent.slots.model._base import JoinClose
from awgbot.agent.updates.model import FleetWhy
from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events, fleet, migration, updates
from awgbot.render.gateway import join, why

TZ = timezone(timedelta(hours=3))
SLOT = {"id": 3, "name": "Дача"}
GW = f'«<a data-ref="slot:3">{SLOT["name"]}</a>»'
FAILED = {"id": 4, "name": "Гараж"}
FAILED_GW = f'«<a data-ref="slot:4">{FAILED["name"]}</a>»'
HEAD = join.head(SLOT["name"]) + "\n\n"
HOSTS = [{"addr": "203.0.113.7", "host": "gw-one"}, {"addr": "198.51.100.9", "host": ""}]


def _shown(kind: str, variant: str, fields: dict) -> str:
    known = set(catalog()[kind].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(kind, variant, "admin")
    assert tmpl is not None, (kind, variant)
    return tmpl.marked(fields, TZ)


def _join(variant: str, **extra: object) -> str:
    return _shown(ev.evt_gateway_join_progress, variant,
                  {"slot": SLOT, "join": "0123456789abcdef", "state": "waiting", **extra})


# ── ход подключения шлюза ────────────────────────────────────────────────────

def test_the_join_message_follows_the_steps_of_pairing():
    addr, host = HOSTS[0]["addr"], HOSTS[0]["host"]
    ask = "\n\n" + join.ASK
    cases = [
        ("issued", {"left": 3}, join.ISSUED_TAIL),
        ("connected", {"hosts": HOSTS[:1]}, join.connected(addr, host, False) + ask),
        ("reconnected", {"hosts": HOSTS[:1]}, join.connected(addr, host, True) + ask),
        ("two_hosts", {"hosts": HOSTS}, join.two_hosts((addr, host), (HOSTS[1]["addr"], "")) + ask),
        ("wrong_code", {"left": 2}, join.code_wrong(2)),
    ]
    outputs = [_join(variant, **fields) for variant, fields, _ in cases]
    assert outputs == [HEAD + tail for _, _, tail in cases]
    assert len(set(outputs)) == len(cases)
    assert all(f"<code>{addr}</code>" in out and host in out for out in outputs[1:4])
    assert f"<code>{HOSTS[1]['addr']}</code>" in outputs[3]
    assert outputs[3].index(addr) < outputs[3].index(HOSTS[1]["addr"])
    assert outputs[4].endswith("2") and outputs[4] != _join("wrong_code", left=1)


def test_two_hosts_with_a_single_address_reads_as_a_plain_connection():
    assert _join("two_hosts", hosts=HOSTS[:1]) == _join("connected", hosts=HOSTS[:1])


def test_the_name_is_escaped_in_the_head():
    got = _shown(ev.evt_gateway_join_progress, "issued", {"slot": {"id": 3, "name": "A&\"B"}, "join": "x",
                                                         "state": "waiting"})
    assert got.split("\n\n")[0] == join.head('A&"B')
    assert "«A&amp;&quot;B»</b>" in got and 'A&"B' not in got


@pytest.mark.parametrize("variant", ["accepted", "linked"])
def test_after_the_code_the_message_says_it_is_connecting(variant):
    assert _join(variant) == join.accepted(GW)


def test_done_names_the_agent_release_when_the_event_carries_it():
    bare = _join("done")
    versioned = _join("done", version="5.0.0")
    assert bare == join.done(GW, "") and GW in bare
    assert versioned == join.done(GW, "5.0.0") and versioned.startswith(bare + ": ")
    assert versioned.endswith("v5.0.0") and "v5.0.0" not in bare


def test_closed_is_told_by_how_it_was_closed():
    expected = {"cancel": join.cancelled, "code": join.refused, "expired": join.expired, "": join.closed}
    got = {code: _join("closed", close=code) for code in expected}
    assert got == {code: words(GW) for code, words in expected.items()}
    assert len(set(got.values())) == len(expected)
    assert all(GW in line for line in got.values())


def test_every_close_reason_has_its_words():
    assert set(get_args(JoinClose)) <= set(join._CLOSED)


# ── ход обновления сервера AWG и шлюзов ──────────────────────────────────────

def _fleet(variant: str, **extra: object) -> str:
    return _shown(ev.evt_softwareUpdate_fleet_progress, variant, {"run": "a1b2c3d4", "tag": "5.0.1", **extra})


def test_the_run_message_follows_steps_and_outcomes():
    started = _fleet("started", n=1, total=3).splitlines()
    step = _fleet("step", n=2, total=3, slot=SLOT).splitlines()
    assert len(started) == 2 and started[0].startswith("⏳ <b>") and started[0].endswith("v5.0.1</b>")
    assert re.findall(r"\d+", started[1]) == ["1", "3"]
    assert step[:2] == [started[0], started[1].replace("1", "2")]
    assert len(step) == 3 and step[2].startswith(f"🟡 {GW} — ")
    rolling = _fleet("rolling_back", n=2, total=3, slot=SLOT, failed_slot=FAILED, reason="gw_no_answer").splitlines()
    assert len(rolling) == 3 and rolling[0] != started[0] and "v5.0.1" in rolling[0]
    assert rolling[1].startswith(f"⚠️ {FAILED_GW} — ") and GW not in rolling[1]
    assert rolling[1].endswith(fleet.WHY["gw_no_answer"])
    assert rolling[2].startswith(f"↩️ {GW} — ") and rolling[2] != step[2]
    done = _fleet("done")
    assert done.startswith("✅ <b>") and done.endswith("v5.0.1</b>") and "\n" not in done
    rolled = _fleet("rolled_back", reason="server_silent", os="boom").splitlines()
    assert len(rolled) == 3 and rolled[0].startswith("⚠️ <b>") and "v5.0.1" in rolled[0]
    assert rolled[1].startswith(f"⚠️ {fleet.WHO['server'][0]} — ") and rolled[1].endswith(fleet.WHY["server_silent"])
    assert GW not in rolled[1]
    assert rolled[2] == "<code>boom</code>"
    failed = _fleet("rollback_failed", stayed=[{"version": "5.0.1", "reason": "server_not_back"}]).splitlines()
    assert len(failed) == 2 and failed[0].startswith("⚠️ <b>")
    assert "v5.0.1" in failed[0] and failed[0].endswith(fleet.WHY["server_not_back"])
    assert f": {fleet.WHO['server'][1]} " in failed[0] and fleet.WHO["server"][0] not in failed[0]
    assert "🔁" in failed[1] and failed[1].endswith(updates.AGENT_JOURNAL)
    assert len({started[0], rolling[0], done, rolled[0], failed[0]}) == 5


def test_a_gateway_failure_shows_its_code_and_a_failure_without_slot_names_the_gateway():
    head, reason = _fleet("rolled_back", reason="gateway", code="disk").splitlines()
    assert "v5.0.1" in head and reason.startswith(f"⚠️ {fleet.WHO['gateway'][0]} — ")
    assert reason.endswith(f'{fleet.WHY["gateway"]} (<code>disk</code>)')
    named = _fleet("rolled_back", reason="gateway", code="disk", failed_slot=FAILED).splitlines()
    assert named[0] == head and FAILED_GW in named[1] and FAILED_GW not in reason
    assert reason != named[1]


def _stay(slot: dict | None = None, **why: object) -> dict:
    return {**({"slot": slot} if slot else {}), "version": "5.0.1", **why}


def test_the_one_that_stayed_and_the_one_that_failed_are_different_lines():
    head, own_os, failed, os, lost, tail = _fleet(
        "rollback_failed", failed_slot=FAILED, reason="gateway", code="fetch", os="DUMMY fetch",
        stayed=[_stay(SLOT, reason="gw_revert_no_answer", os="DUMMY unit")]).splitlines()
    assert head.startswith("⚠️ <b>") and GW in head and FAILED_GW not in head
    assert head.endswith(f"v5.0.1 — {fleet.WHY['gw_revert_no_answer']}")
    assert lost == updates.LOST
    assert (own_os, os) == ("<code>DUMMY unit</code>", "<code>DUMMY fetch</code>"), "текст системы не под своим хостом"
    assert failed == _fleet("rolled_back", failed_slot=FAILED, reason="gateway", code="fetch").splitlines()[1]
    assert FAILED_GW in failed and not tail.endswith(".")


def test_a_possible_loss_is_told_after_the_reason_only_where_something_was_returned():
    """Отказ до установки ничего не вернул и потерять ничего не мог; не вернулся сервер — откат на нём и кончился."""
    told = _fleet("rolled_back", failed_slot=FAILED, reason="gateway", code="silent", restored=True).splitlines()
    plain = _fleet("rolled_back", failed_slot=FAILED, reason="gateway", code="silent").splitlines()
    assert told == [*plain, updates.LOST]
    assert updates.LOST in _fleet("rollback_failed", stayed=[_stay(SLOT)])
    assert updates.LOST not in _fleet("rollback_failed", stayed=[_stay(reason="server_no_prev")])


def test_several_that_stayed_take_a_line_each():
    stayed = [_stay(reason="server_not_back"), _stay(SLOT, reason="gateway", code="host", os="DUMMY unit"),
              _stay(FAILED)]
    got = _fleet("rollback_failed", stayed=stayed).splitlines()
    assert len(got) == 6 and got[0].endswith(":")
    assert got[1].startswith(fleet.WHO["server"][0]) and got[1].endswith(fleet.WHY["server_not_back"])
    assert got[2].startswith(GW) and got[3] == "<code>DUMMY unit</code>"
    assert got[4].startswith(FAILED_GW) and got[4].endswith("v5.0.1"), "причина не известна, а что-то сказано"


def test_a_cancelled_run_names_each_gateway_it_did_not_find_connected():
    plain = _fleet("rolled_back", failed_slot=FAILED, reason="gateway", code="fetch").splitlines()
    got = _fleet("rolled_back", failed_slot=FAILED, reason="gateway", code="fetch",
                 absent=[SLOT, FAILED]).splitlines()
    assert got[:len(plain)] == plain and len(got) == len(plain) + 2
    assert [line.startswith(f"🟡 {who} ") for line, who in zip(got[-2:], (GW, FAILED_GW))] == [True, True]
    failed = _fleet("rollback_failed", stayed=[_stay(SLOT, reason="gw_revert_no_answer")], absent=[FAILED])
    missed = failed.splitlines()[1]
    assert missed.startswith(f"🟡 {FAILED_GW} ") and missed.endswith("v5.0.1") and len(failed.splitlines()) == 4
    many = _fleet("rolled_back", absent=[SLOT] * (fleet.STAYED_SHOWN + 3)).splitlines()
    assert sum(GW in x for x in many) == fleet.STAYED_SHOWN and " 3 " in many[-1]


def test_an_event_without_the_list_is_still_drawn():
    """Строка прежнего вида, уже лежавшая в очереди."""
    head, failed, tail = _fleet("rollback_failed", failed_slot=FAILED, reason="gw_no_answer").splitlines()
    assert head.endswith("</b>") and FAILED_GW in failed and tail.endswith(updates.AGENT_JOURNAL)


def test_a_whole_fleet_that_stayed_fits_the_message():
    long = {"id": 3, "name": "Ш" * 64}
    stayed = [_stay(long, reason="gateway", code="host", os="x" * 500)] * 31
    got = _fleet("rollback_failed", failed_slot=long, reason="gateway", code="install", os="y" * 500, stayed=stayed,
                 absent=[long] * 31)
    assert len(got) <= updates.TG_LIMIT
    assert got.count("<code>x") == fleet.STAYED_SHOWN
    [more] = [x for x in got.splitlines() if x.startswith("…")]
    assert f" {62 - fleet.STAYED_SHOWN} " in more, "не названные вместе с пропустившими откат не посчитаны"


def _not_back(variant: str, **extra: object) -> str:
    return _shown(ev.evt_gateway_revert_failed, variant, {"slot": SLOT, "version": "5.0.1", "prev": "5.0.0", **extra})


@pytest.mark.parametrize("variant", ["run", "back"])
@pytest.mark.parametrize("code,key,n", [("older", "v5.0.2", 0), ("generation", "", 3), ("fetch", "", 0)])
def test_not_back_names_the_gateway_code_by_its_words_and_the_system_text_apart(variant, code, key, n):
    said = _not_back(variant, reason="gateway", code=code, key=key, generation=n, os="DUMMY <disk>&")
    [head] = [x for x in said.split("\n") if why.upd_why(code, key, n) in x]
    [detail] = [x for x in said.split("\n") if "DUMMY" in x]
    assert "gateway" not in head and "DUMMY" not in head, "код вместо слов или текст системы — не отдельной строкой"
    assert "DUMMY &lt;disk&gt;&amp;" in detail


@pytest.mark.parametrize("variant", ["run", "back"])
def test_not_back_of_another_reason_takes_the_words_of_the_run(variant):
    assert fleet.WHY["gw_revert_no_answer"] in _not_back(variant, reason="gw_revert_no_answer")


@pytest.mark.parametrize("variant", ["run", "back"])
def test_an_unknown_gateway_code_is_the_general_phrase_with_the_code(variant):
    got = _not_back(variant, reason="gateway", code="future_code")
    assert fleet.WHY["gateway"] in got and "<code>future_code</code>" in got


@pytest.mark.parametrize("variant", ["rolling_back", "rolled_back"])
@pytest.mark.parametrize("code,key", [("silent", ""), ("older", "5.0.2")])
def test_the_run_names_the_gateway_code_by_its_words(variant, code, key):
    got = _fleet(variant, reason="gateway", code=code, key=key)
    assert why.upd_why(code, key) in got
    assert code not in got and fleet.WHY["gateway"] not in got


def test_the_rollback_names_the_generation_and_not_the_step_number():
    got = _fleet("rolling_back", reason="gateway", code="generation", n=2, total=3, generation=3)
    assert why.upd_why("generation", "", 3) in got and why.upd_why("generation", "", 2) not in got
    bare = _fleet("rolling_back", reason="gateway", code="generation", n=2, total=3)
    assert why.upd_why("generation") in bare and why.upd_why("generation", "", 2) not in bare


def test_every_fleet_reason_has_words():
    assert set(get_args(FleetWhy)) == set(fleet.WHY)


# ── новый интерфейс стал основным ───────────────────────────────────────────

def test_the_promoted_interface_does_not_promise_a_restart_already_done():
    base = _shown(ev.evt_migration_promoted, "", {"interface": "awg1"})
    assert base == migration.migration_promoted("awg1")
    assert "<code>awg1</code>" in base.splitlines()[0] and "<code>.conf.old</code>" in base
    named = _shown(ev.evt_migration_promoted, "", {"interface": "awg1", "former": "awg0"})
    assert named == migration.migration_promoted("awg1", former="awg0")
    assert "<code>awg0</code>" in named and "<code>awg0.conf.old</code>" in named, named
    with_dns = _shown(ev.evt_migration_promoted, "", {"interface": "awg1", "dns": "192.0.2.53"})
    assert with_dns == migration.migration_promoted("awg1", dns="192.0.2.53")
    assert with_dns.splitlines()[:-1] == base.splitlines()
    assert with_dns.splitlines()[-1].startswith("🔒 ") and "<code>192.0.2.53</code>" in with_dns
