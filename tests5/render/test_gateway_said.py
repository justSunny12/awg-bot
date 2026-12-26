"""Уведомления о шлюзе: молчит и снова на связи, конфигурация разошлась и сошлась, подключение не завершилось,
шлюз настроен, РФ-доступ не работает из-за шлюза, шлюз перезагрузился, настройки шлюза с сервера AWG.

Цена ошибки: имя шлюза приходит пустой ссылкой или пустыми кавычками, и фраза остаётся без подлежащего; шлюз
перезагрузился, а уведомление говорит о боте, которого на шлюзе нет; группы и причина настроек из копии — кодами;
срок и дата — с меткой пояса, которой у уведомлений нет; «весь список» расхождений теряется; отбой не гасит
тревогу своего шлюза; чужое имя ломает разметку.
"""
from __future__ import annotations

import re
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import get_args

import pytest

from awgbot.agent.gw.keep.model import NotReturned
from awgbot.agent.wire.gwchan.keep import KeepGroup
from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import backup, events, health, regional
from awgbot.render import routing as access
from awgbot.render.events import ref
from awgbot.render.gateway import drift, server
from awgbot.render.words import gw_link

TZ = timezone(timedelta(hours=3))
SLOT = {"id": 3, "name": "Дача"}
GONE = {"id": 3, "name": ""}
LINK = ref("slot", 3, "Дача")
UGLY = {"id": 3, "name": "A<b>&"}
UGLY_SHOWN = "A&lt;b&gt;&amp;"
DATED = re.compile(r"\b\d{2}\.\d{2} \d{2}:\d{2}\b")
RAW = tomllib.loads(Path(ev.__file__).with_name("events.toml").read_text(encoding="utf-8"))


def _shown(kind: str, variant: str, fields: dict) -> str:
    known = set(catalog()[kind].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(kind, variant, "admin")
    assert tmpl is not None, (kind, variant)
    return tmpl.marked(fields, TZ)


def _bare(got: str) -> None:
    """Имени нет: ни ссылки, ни пустых кавычек, ни пустого выделения."""
    assert "data-ref" not in got and "«»" not in got and "<b></b>" not in got, got


def _soon() -> str:
    """Момент этого года: год в дате не показывается."""
    return datetime.now(TZ).replace(month=1, day=15, hour=13, minute=7, second=0, microsecond=0).isoformat()


# ── шлюз молчит и снова на связи ─────────────────────────────────────────────

SILENT = [(ev.evt_gateway_silent, v, server.silent_link) for v in ("link", "link_calm")] + \
         [(ev.evt_gateway_silent, v, server.silent_agent) for v in ("agent", "agent_calm")] + \
         [(ev.evt_gateway_heard, "", server.heard)]


@pytest.mark.parametrize("kind, variant, words", SILENT)
def test_a_silent_gateway_is_named_in_quotes_by_a_link_to_its_card(kind, variant, words):
    assert _shown(kind, variant, {"slot": SLOT}) == words(f"«{LINK}»")
    gone = _shown(kind, variant, {"slot": GONE})
    assert gone == words(gw_link("", 3))
    _bare(gone)
    assert UGLY_SHOWN in _shown(kind, variant, {"slot": UGLY})


def test_the_calm_variants_say_the_same_as_the_loud_ones():
    for loud, calm in (("link", "link_calm"), ("agent", "agent_calm")):
        assert _shown(ev.evt_gateway_silent, loud, {"slot": SLOT}) == _shown(ev.evt_gateway_silent, calm, {"slot": SLOT})
    assert _shown(ev.evt_gateway_silent, "link", {"slot": SLOT}) != _shown(ev.evt_gateway_silent, "agent", {"slot": SLOT})


@pytest.mark.parametrize("alarm, back", [(ev.evt_gateway_silent, ev.evt_gateway_heard),
                                         (ev.evt_gateway_config_drift, ev.evt_gateway_config_drift_cleared),
                                         (ev.evt_regionalRouting_unavailable, ev.evt_regionalRouting_restored)])
def test_the_all_clear_takes_down_the_alarm_of_its_gateway(alarm, back):
    assert RAW[back].get("clears") is True
    assert RAW[back]["thread"] == RAW[alarm]["thread"] and "{slot}" in RAW[alarm]["thread"]


# ── конфигурация шлюза ───────────────────────────────────────────────────────

def _drift(slot: dict, cut: bool) -> str:
    items = [{"kind": "env", "key": "lan_subnets", "mine": "192.0.2.0/24", "theirs": ""}]
    return _shown(ev.evt_gateway_config_drift, "", {"slot": slot, "items": items} | ({"cut": True} if cut else {}))


def test_the_drift_names_the_gateway_by_a_link_and_cut_values_lead_to_the_whole_list():
    cut, full = _drift(SLOT, True), _drift(SLOT, False)
    head = cut.splitlines()[0]
    assert LINK in head and head.index(LINK) < head.index(":")
    whole = ref("drift", 3, drift.ALL_LIST)
    assert whole in cut.splitlines()[-1] and whole not in full and "data-ref=\"drift" not in full


def test_a_drift_of_a_gateway_without_a_name_has_no_empty_link():
    got = _drift(GONE, False)
    assert got.splitlines()[0].startswith(f"🛰 {gw_link('', 3)}:")
    _bare(got.splitlines()[0])
    assert UGLY_SHOWN in _drift(UGLY, False).splitlines()[0]


def test_the_drift_cleared_names_the_gateway_or_its_number():
    assert _shown(ev.evt_gateway_config_drift_cleared, "", {"slot": SLOT}) == server.drift_cleared(LINK)
    gone = _shown(ev.evt_gateway_config_drift_cleared, "", {"slot": GONE})
    assert gone == server.drift_cleared(gw_link("", 3))
    _bare(gone)


# ── подключение не завершилось, шлюз настроен ────────────────────────────────

@pytest.mark.parametrize("replace", [False, True])
def test_the_expired_join_shows_the_deadline_with_a_date_and_without_a_zone(replace):
    got = _shown(ev.evt_gateway_join_failed, "expired", {"slot": SLOT, "replace": replace, "until": _soon()})
    assert "15.01 13:07" in got and "UTC" not in got
    assert f"«{LINK}»" in got
    assert server.until("", TZ, None) == ""


def test_a_join_of_a_removed_slot_keeps_the_name_without_a_link():
    got = _shown(ev.evt_gateway_join_failed, "stuck", {"slot": SLOT, "removed": True})
    assert "«Дача»" in got
    _bare(got)


def test_the_installed_gateway_is_named_in_bold_and_without_a_name_says_no_empty_bold():
    assert "<b>Дача</b>" in _shown(ev.evt_gateway_installed, "", {"slot": SLOT})
    gone = _shown(ev.evt_gateway_installed, "", {"slot": GONE})
    _bare(gone)
    assert gone == server.installed("")
    assert UGLY_SHOWN in _shown(ev.evt_gateway_installed, "", {"slot": UGLY})


# ── РФ-доступ не работает из-за шлюза ────────────────────────────────────────

@pytest.mark.parametrize("variant, verdict", [("gateway_down", "down"), ("no_path", regional.PROBE_NO_PATH)])
def test_an_unavailable_gateway_says_what_the_probe_on_enabling_says(variant, verdict):
    got = _shown(ev.evt_regionalRouting_unavailable, variant, {"slot": SLOT})
    assert got == access.gateway_warning(verdict, at_start=False, gw=LINK, ok="ok", no_path=regional.PROBE_NO_PATH)
    assert got.startswith("⚠️") and not got.endswith(".")


@pytest.mark.parametrize("variant, verdict", [("gateway_down", "down"), ("no_path", regional.PROBE_NO_PATH)])
@pytest.mark.parametrize("slot", [GONE, {"id": 0, "name": ""}])
def test_an_unavailable_gateway_without_a_name_is_the_gateway_of_the_access(variant, verdict, slot):
    got = _shown(ev.evt_regionalRouting_unavailable, variant, {"slot": slot})
    assert got == access.gateway_warning(verdict, at_start=False, gw="", ok="ok", no_path=regional.PROBE_NO_PATH)
    assert got != _shown(ev.evt_regionalRouting_unavailable, variant, {"slot": SLOT})
    _bare(got)


def test_dead_standbys_follow_on_their_own_line_without_a_period():
    also = [{"id": 4, "name": "Резерв"}, {"id": 5, "name": ""}]
    got = _shown(ev.evt_regionalRouting_unavailable, "gateway_down", {"slot": SLOT, "also": also})
    head, tail = got.split("\n")
    assert head == _shown(ev.evt_regionalRouting_unavailable, "gateway_down", {"slot": SLOT})
    assert tail == regional.standby_also_down([ref("slot", 4, "Резерв"), gw_link("", 5)])
    assert not tail.endswith(".") and "data-ref=\"slot:5\"" not in tail


# ── события самого шлюза ─────────────────────────────────────────────────────

def test_a_rebooted_gateway_says_its_agent_is_back_not_a_bot():
    got = _shown(ev.evt_health_host_rebooted, "gateway", {"host": "pi<1>"})
    server_said = _shown(ev.evt_health_host_rebooted, "server", {"host": "awg-srv"})
    assert "pi&lt;1&gt;" in got and got != server_said
    assert "бот" not in got.replace("работ", "")
    assert got == health.host_rebooted("pi<1>", "агента")
    assert "  " not in health.host_rebooted("", "агента")


def test_every_settings_group_and_reason_has_words():
    assert set(backup.KEEP_GROUPS) == set(get_args(KeepGroup))
    assert set(backup.KEEP_WHY) == set(get_args(NotReturned))
    assert len(set(backup.KEEP_GROUPS.values())) == len(backup.KEEP_GROUPS)


def test_returned_settings_are_named_by_words_and_dated_without_a_zone():
    groups = list(get_args(KeepGroup))
    got = _shown(ev.evt_backup_gateway_settings_returned, "", {"groups": groups + ["later"], "at": _soon()})
    assert all(backup.KEEP_GROUPS[g] in got for g in groups) and not any(g in got for g in groups + ["later"])
    assert DATED.search(got) and "UTC" not in got
    bare = _shown(ev.evt_backup_gateway_settings_returned, "", {"groups": ["later"]})
    assert backup.KEEP_ALL in bare and "?" not in bare and not DATED.search(bare)


def test_settings_not_returned_say_why_by_words_and_show_the_system_text():
    got = _shown(ev.evt_backup_gateway_settings_not_returned, "", {"reason": "ssh", "os": "EACCES <x>"})
    first, second = got.split("\n")
    assert backup.KEEP_WHY["ssh"] in first and "ssh" not in first.replace("SSH", "")
    assert second == "<code>EACCES &lt;x&gt;</code>"
    other = _shown(ev.evt_backup_gateway_settings_not_returned, "", {"reason": "later"})
    assert backup.KEEP_WHY_UNKNOWN in other and "later" not in other and "\n" not in other
