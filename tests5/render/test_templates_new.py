"""Шаблоны событий, которых в прежнем выпуске не было: ручная правка конфига интерфейса, линия выпусков
шлюза слота, РФ-доступ погашен из-за чужой линии, значения файла настроек не приняты, шлюз другой линии
в сопряжении.

Цена ошибки: событие уходит человеку запасной строкой с именем; перечень возвращённых устройств или
непринятых значений теряется; у кода причины нет слов.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import get_args

from awgbot.agent.settings.model import FlawWhy
from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events, interface, notice, profile as profile_words, regional, service
from awgbot.render.gateway import join

TZ = timezone(timedelta(hours=3))
SLOT = {"id": 3, "name": "Дача"}
GW = f'«<a data-ref="slot:3">{SLOT["name"]}</a>»'


def _shown(kind: str, variant: str, fields: dict) -> str:
    known = set(catalog()[kind].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(kind, variant, "admin")
    assert tmpl is not None, (kind, variant)
    return tmpl.marked(fields, TZ)


def test_a_noted_edit_names_the_interface():
    got = _shown(ev.evt_interface_config_edited, "noted", {"iface": "awg0"})
    assert "<code>awg0</code>" in got and got.startswith("⚠️") and not got.endswith(".")


def test_restored_peers_list_the_devices_by_reference_with_the_rest_counted():
    got = _shown(ev.evt_interface_config_edited, "restored",
                 {"iface": "awg0", "devices": [{"id": 40, "name": "Ноут<1>"}], "count": 3})
    head, middle, last = got.split("\n")
    assert "<code>awg0</code>" in head and not head.endswith(".")
    assert middle.endswith(".")
    device = '<a data-ref="device:40">Ноут&lt;1&gt;</a>'
    assert got == interface.config_restored("awg0", [device], 3)
    assert device in last and last.endswith("2")
    assert last != interface.config_restored("awg0", [device], 1).splitlines()[-1]


def test_restored_without_names_ends_on_the_middle_line_without_a_period():
    got = _shown(ev.evt_interface_config_edited, "restored", {"iface": "awg0", "devices": [], "count": 0})
    assert len(got.split("\n")) == 2 and not got.endswith(".")


def test_the_gateway_line_names_who_updates_and_to_what():
    gw = _shown(ev.evt_gateway_line_other, "gateway", {"slot": SLOT, "version": "5.0.0", "need": "6.0.0"})
    server = _shown(ev.evt_gateway_line_other, "server", {"slot": SLOT, "version": "7.0.0", "need": "7.0.0"})
    assert gw == join.line_other_gateway(GW, "5.0.0", "6.0.0")
    assert server == join.line_other_server(GW, "7.0.0", "7.0.0")
    assert GW in gw and "v5.0.0" in gw and gw.endswith("v6.0.0")
    assert GW in server and server.endswith("v7.0.0")
    assert gw != join.line_other_server(GW, "5.0.0", "6.0.0")
    bare = _shown(ev.evt_gateway_line_other, "gateway", {"slot": SLOT, "need": "6.0.0"})
    assert bare == join.line_other_gateway(GW, "", "6.0.0")
    assert "vNone" not in bare and bare.endswith("v6.0.0") and "v5.0.0" not in bare
    back = _shown(ev.evt_gateway_line_back, "", {"slot": SLOT, "version": "6.0.0"})
    assert back.startswith("🟢") and GW in back and back.endswith("v6.0.0")


def test_routing_off_for_another_line_names_the_gateway_and_the_others():
    also = [{"id": 4, "name": "Резерв"}]
    got = _shown(ev.evt_regionalRouting_unavailable, "line", {"slot": SLOT, "also": also})
    first = got.split("\n")[0]
    assert events.ref("slot", 3, SLOT["name"]) in first and events.ref("slot", 4, also[0]["name"]) in first
    assert got.endswith(regional.effect_line())


def test_refused_settings_list_every_value_with_its_reason():
    items = [{"file": "agent/updates.yaml", "key": "updates.poll_hour", "why": "range", "value": "25", "kept": True},
             {"file": "agent/mail.yaml", "key": "", "why": "file", "value": "", "kept": False},
             {"file": "agent/mail.yaml", "key": "mail.nosuch", "why": "unknown", "value": "1", "kept": False}]
    start = _shown(ev.evt_service_settings_refused, "start", {"items": items})
    edit = _shown(ev.evt_service_settings_refused, "edit", {"items": items})
    assert start.split("\n")[0] == service.SETTINGS_START and edit.split("\n")[0] == service.SETTINGS_EDIT
    lines = edit.split("\n")[1:]
    assert lines == [
        service.flaw_line("agent/updates.yaml", "updates.poll_hour", "range", "25"),
        service.flaw_line("agent/mail.yaml", "", "file", ""),
        service.flaw_line("agent/mail.yaml", "mail.nosuch", "unknown", "1")]
    assert start.split("\n")[1:] == [lines[0] + service.KEPT[0], lines[1] + service.FELL[1], lines[2]], \
        "при старте строка не говорит, что действует"
    assert lines[0].startswith("• <code>updates.poll_hour</code> = <code>25</code>")
    assert "<code>agent/updates.yaml</code>" in lines[0] and lines[0].endswith(service.FLAW["range"])
    assert lines[1] == f"• <code>agent/mail.yaml</code>: {service.FLAW['file']}"


def test_a_broken_settings_file_shows_where_the_parse_failed():
    """Сообщение о смещённой ошибке разбора отличается от прежнего местом; места не узнать — строка без него."""
    def line(value: str) -> str:
        got = _shown(ev.evt_service_settings_refused, "edit",
                     {"items": [{"file": "agent/mail.yaml", "key": "", "why": "file", "value": value}]})
        return got.split("\n")[1]

    bare, here, there = line(""), line("2:9,3:1"), line("5:17")
    assert here != bare and there != here, "место ошибки разбора не видно"
    assert all(n in here for n in ("2", "9", "3")) and "17" in there and "5" in there
    assert here.startswith(bare) and there.startswith(bare), "строка о файле изменилась не только местом"


def test_every_settings_flaw_has_words():
    assert set(get_args(FlawWhy)) == set(service.FLAW)


def test_a_gateway_of_another_line_in_pairing_names_both_releases():
    got = _shown(ev.evt_gateway_join_progress, "refused_release",
                 {"slot": SLOT, "join": "x", "state": "connected", "version": "6.1.0", "need": "5.0.0"})
    head = join.head(SLOT["name"]) + "\n\n"
    assert got == head + join.refused_release("6.1.0", "5.0.0")
    assert got.startswith(head + "⚠️") and "v6.1.0" in got and "v5.0.0" in got
    bare = _shown(ev.evt_gateway_join_progress, "refused_release",
                  {"slot": SLOT, "join": "x", "state": "connected", "need": "5.0.0"})
    assert bare == head + join.refused_release("", "5.0.0")
    assert "v6.1.0" not in bare and "vNone" not in bare and bare != got


def test_the_activation_notice_names_who_claimed_as_the_previous_release_did():
    """4.2.0: «@короткое имя», иначе полное имя, иначе номер — скобки не пустеют."""
    profile = {"id": 4, "name": "Ксюша"}

    def who(account: dict) -> str:
        got = _shown(ev.evt_profile_invite_activated, "plain", {"profile": profile, "account": account})
        return got.rsplit("(", 1)[1].rstrip(")")

    base = {"provider": "telegram", "subject": "100200300"}
    name = "Ксюша К"
    assert who({**base, "name": name, "handle": "ks"}) == "@ks"
    assert who({**base, "name": name}) == name
    assert who({**base, "name": ""}) == "100200300"
    upgraded = _shown(ev.evt_profile_invite_activated, "guest_upgraded",
                      {"profile": profile, "account": {**base, "name": "", "handle": "ks"},
                       "donor": {"id": 5, "name": "Боря"}, "moved": [], "limit": 2})
    expected = profile_words.activated_admin_notice(events.ref("profile", profile["id"], profile["name"]), "@ks")
    assert upgraded.splitlines()[0] == expected and expected.endswith("(@ks)")


# ── шлюз не вернулся на прежнюю версию после хода ────────────────────────────

def _not_back(**extra) -> str:
    return _shown(ev.evt_gateway_revert_failed, "run", {"slot": SLOT, "version": "5.0.2", **extra})


def test_the_gateway_not_back_names_both_versions_and_the_reason():
    term = _not_back(prev="5.0.1", reason="gw_revert_no_answer")
    head, last = term.split("\n")
    assert head.startswith("⚠️ " + GW) and "v5.0.1" in head and "v5.0.2" in head
    assert not head.endswith(".") and not last.endswith(".") and "." in last
    revert = _not_back(prev="5.0.1", reason="gateway", code="revert").split("\n")[0]
    assert "<code>" not in revert and revert != term.split("\n")[0], "у кода «revert» нет слов"


def test_the_gateway_not_back_last_line_names_the_button_and_the_release():
    # кнопка ведёт ход одним нажатием — строка обязана сказать, к какому выпуску
    last = _not_back(prev="5.0.1", reason="gw_revert_no_answer").split("\n")[-1]
    assert notice.UPDATE_ALL in last and "v5.0.2" in last


def test_the_gateway_not_back_with_the_system_text_has_it_on_its_own_line():
    got = _not_back(prev="5.0.1", reason="gateway", code="host", os="DUMMY <said> no")
    lines = got.split("\n")
    assert len(lines) == 3 and lines[1] == "<code>DUMMY &lt;said&gt; no</code>"
    assert "<code>host</code>" not in lines[0], "у кода «host» нет слов"


def test_the_gateway_not_back_without_prev_has_no_bare_v():
    got = _not_back(reason="gw_revert_no_answer")
    assert "v5.0.2" in got and "vNone" not in got and " v " not in got
    assert got != _not_back(prev="5.0.1", reason="gw_revert_no_answer")


def test_the_gateway_not_back_plain_form_has_no_tags():
    tmpl = events.find(ev.evt_gateway_revert_failed, "run", "admin")
    assert tmpl is not None
    got = tmpl.plain({"slot": SLOT, "version": "5.0.2", "prev": "5.0.1", "reason": "gateway", "code": "host",
                      "os": "DUMMY"}, TZ)
    assert "<" not in got and SLOT["name"] in got


def test_a_removed_stranger_names_its_addresses_and_interface_escaped():
    got = _shown(ev.evt_interface_foreign_peer_found, "removed", {"addresses": "fd00::5/128, <x>", "iface": "awg<0>",
                                                                       "more": 0})
    assert got.startswith("🚨") and not got.endswith(".")
    assert "<code>fd00::5/128, &lt;x&gt;</code>" in got and "<code>awg&lt;0&gt;</code>" in got
