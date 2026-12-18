"""Настройки наблюдения шлюза по документу сервера."""
from __future__ import annotations

import json

from awgbot.agent.wire.gwchan import doc, prints

from ._make import APPLIED, WATCH_DEFAULTS, document, note_codes


def _watch(**changed: object) -> dict[str, object]:
    out: dict[str, object] = dict(WATCH_DEFAULTS)
    for key, value in changed.items():
        out[key.replace("__", ".")] = value
    return out



# ── наблюдение ───────────────────────────────────────────────────────────────

def test_the_watch_values_of_the_server_lie_in_the_gateway_settings(rig):
    sent = _watch(resource_alerts__thresholds_percent__cpu=91, app__gateway__monitor_minutes=7)
    ack = rig.send(document(watch=sent))
    [call] = rig.scene.calls("settings.fed_put")
    put = {str(h.key): json.loads(h.value) for h in call["items"]}
    assert put == {"resource_alerts.thresholds_percent.cpu": 91, "app.gateway.monitor_minutes": 7}, \
        "записаны не только расходящиеся значения"
    assert rig.scene.watch == sent
    assert ack is not None and "watch" in ack.applied, ack
    [ev] = rig.events.of(APPLIED)
    assert "watch" in ev.fields["sections"], ev.fields


def test_the_same_watch_values_write_nothing(rig):
    ack = rig.send(document(watch=_watch()))
    assert rig.scene.calls("settings.fed_put") == []
    assert ack is not None and "watch" in ack.applied, ack


def test_a_toggle_and_the_number_one_are_different_values(rig):
    """Тумблер `true` стоит, сервер прислал 1 — это другое значение: оно уходит записи, а не считается тем же."""
    rig.send(document(watch=_watch(resource_alerts__enabled=1)))
    [call] = rig.scene.calls("settings.fed_put")
    assert [str(h.key) for h in call["items"]] == ["resource_alerts.enabled"]


def test_a_value_out_of_the_limits_of_the_gateway_key_fails_the_section(rig):
    rig.scene.fed_refuse = "app.gateway.temp_alert_c"
    ack = rig.send(document(watch=_watch(app__gateway__temp_alert_c=101)))
    assert rig.scene.watch == dict(WATCH_DEFAULTS), "значение вне пределов легло"
    assert ack is not None and "watch" not in ack.applied, ack
    why = ack.failed["watch"]
    assert (why.c, why.k) == ("watch_value", "app.gateway.temp_alert_c"), why


def test_an_unwritten_file_fails_the_section_as_write(rig):
    rig.scene.fed_refuse, rig.scene.fed_why = "app.timezone", "write"
    ack = rig.send(document(watch=_watch(app__timezone="Asia/Yekaterinburg")))
    assert ack is not None and ack.failed["watch"].c == "write", ack


def test_without_the_watch_section_the_settings_are_not_touched(rig):
    rig.send(document(server=doc.ServerSec(name="srv-one")))
    assert rig.scene.calls("settings.fed_put") == []


def test_after_the_document_the_watch_print_matches_the_server_print(rig):
    sent = _watch(app__monitoring__alert_streak=9)
    rig.send(document(watch=sent))
    from ._make import env_fact
    got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints
    assert got.get("watch") == prints.watch_print(sent), "сервер увидит расхождение и пришлёт раздел снова"
