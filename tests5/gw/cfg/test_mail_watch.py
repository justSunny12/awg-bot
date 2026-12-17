"""Почта и наблюдение шлюза — от сервера (`gw/cfg/sections.py`: `mail`, `watch`): молча, без вопросов.

Раздел `mail` — ящик сервера ставится вместо своего, «ящика нет» снимает ящик шлюза, раздела нет (сервер не прочитал
свой ящик) — ящик не трогается. Раздел `watch` — значения сервера ложатся в настройки шлюза (`settings.fed_put`,
только расходящиеся), отказ записи — отказ раздела, ничего не записано.

Цена ошибки: шлюз спрашивает о почте человека, которому некуда ответить; «ящика нет» оставляет на шлюзе прежний
ящик, и аварии уходят с него; «не знаю» сервера снимает рабочий ящик шлюза; порог сервера не доходит до монитора
шлюза или ложится наполовину.
"""
from __future__ import annotations

import json

from awgbot.agent.notify.mail.model import Checked
from awgbot.agent.wire.gwchan import doc, prints

from ._make import APPLIED, WATCH_DEFAULTS, document, draft_of, mail, note_codes


def _watch(**changed: object) -> dict[str, object]:
    out: dict[str, object] = dict(WATCH_DEFAULTS)
    for key, value in changed.items():
        out[key.replace("__", ".")] = value
    return out


# ── почта ────────────────────────────────────────────────────────────────────

def test_the_server_mailbox_replaces_the_own_one_without_a_question(rig):
    rig.scene.box = draft_of(mail(login="own@example.org"))
    ack = rig.send(document(mail=mail()))
    assert rig.scene.asked() == [], "о почте спросили человека"
    assert rig.scene.box is not None and rig.scene.box.login == "box@example.org", "своя почта не заменена"
    assert rig.scene.calls("mail.check"), "ящик записан без проверки входа"
    assert ack is not None and "mail" in ack.applied and ack.wait == {} and ack.declined == {}, ack
    [ev] = rig.events.of(APPLIED)
    assert "mail" in ev.fields["sections"] and "mail_ok" in note_codes(ev.fields), ev.fields


def test_a_mailbox_whose_login_fails_is_applied_with_a_note(rig):
    rig.scene.checked = Checked(ok=False, why="auth", said="535 DUMMY")
    ack = rig.send(document(mail=mail()))
    assert ack is not None and "mail" in ack.applied and "mail" not in ack.failed, ack
    [ev] = rig.events.of(APPLIED)
    assert "mail_check_failed" in note_codes(ev.fields), ev.fields


def test_the_same_mailbox_changes_nothing(rig):
    rig.scene.box = draft_of(mail())
    ack = rig.send(document(mail=mail()))
    assert rig.scene.calls("mail.put") == [] and rig.scene.calls("mail.forget") == []
    assert ack is not None and "mail" in ack.applied, ack


def test_no_mailbox_on_the_server_takes_off_the_own_one_with_one_line(rig):
    rig.scene.box = draft_of(mail(login="own@example.org"))
    ack = rig.send(document(mail=doc.NO_MAIL))
    assert rig.scene.box is None and len(rig.scene.calls("mail.forget")) == 1, "ящик шлюза остался"
    assert rig.scene.calls("mail.put") == [] and rig.scene.asked() == []
    assert ack is not None and "mail" in ack.applied, ack
    [ev] = rig.events.of(APPLIED)
    assert "mail" in ev.fields["sections"] and note_codes(ev.fields) == ["mail_gone"], ev.fields


def test_no_mailbox_where_there_is_none_changes_nothing(rig):
    ack = rig.send(document(mail=doc.NO_MAIL))
    assert rig.scene.calls("mail.forget") == [] and rig.scene.calls("mail.put") == []
    assert ack is not None and "mail" in ack.applied, ack
    assert rig.events.of(APPLIED) == [], "о несменившемся сказано событием"


def test_without_the_mail_section_the_mailbox_is_not_touched(rig):
    """Сервер не прочитал свой ящик — раздела нет: «не знаю» не снимает ящик шлюза."""
    rig.scene.box = draft_of(mail(login="own@example.org"))
    ack = rig.send(document(server=doc.ServerSec(name="srv-one")))
    assert rig.scene.calls("mail.forget") == [] and rig.scene.calls("mail.put") == []
    assert rig.scene.box is not None and rig.scene.box.login == "own@example.org"
    assert ack is not None and "mail" not in ack.applied and "mail" not in ack.failed, ack


def test_an_unread_mailbox_fails_the_section_and_touches_nothing(rig):
    rig.scene.box = draft_of(mail(login="own@example.org"))
    rig.scene.mail.reset("secret").raises("secret", rig_refusal("notify.mail.secret"))
    ack = rig.send(document(mail=doc.NO_MAIL))
    assert rig.scene.calls("mail.forget") == [] and rig.scene.calls("mail.put") == []
    assert ack is not None and "mail" in ack.failed and "mail" not in ack.applied, ack


def rig_refusal(op: str):
    from ._docs import refusal
    return refusal(op)


# ── наблюдение ───────────────────────────────────────────────────────────────

def test_the_watch_values_of_the_server_lie_in_the_gateway_settings(rig):
    sent = _watch(resource_alerts__thresholds_percent__cpu=91, app__gateway__monitor_minutes=7)
    ack = rig.send(document(watch=sent))
    [call] = rig.scene.calls("settings.fed_put")
    put = {str(h.key): json.loads(h.value) for h in call["items"]}
    assert put == {"resource_alerts.thresholds_percent.cpu": 91, "app.gateway.monitor_minutes": 7}, \
        "записаны не только расходящиеся значения"
    assert rig.scene.watch == sent
    assert ack is not None and "watch" in ack.applied and rig.scene.asked() == [], ack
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
