"""Возврат копии настроек с сервера (`gw/keep/model.py`; слово `keep_back`; порт `gw.ask.Asker`):
чистая установка того же устройства — молча, иначе вопросом (`keep_dev`, `keep_same`); ответ человека
«взять» и «оставить своё»; сбой применения ничего не теряет; счёт месяца линка — `gw.host.month_merge`; файервол из
копии ждёт перевыставления обвязки.

Цена ошибки: блок одной машины молча ложится на другую (чужие правила SSH-доступа и ящик); переустановленный шлюз
теряет настройки администратора; копия легла наполовину и своё (умолчания) ушло серверу поверх единственной копии;
пароль ящика попадает в событие или отказ; счёт месяца начинается с нуля после переустановки.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.gw.ask.model import Answered
from awgbot.agent.gw.host.model import Reasserted
from awgbot.agent.wire.gwchan import keep
from awgbot.proto.errors import ApiError

from ._make import (AT, MAIL_PASSWORD, MAIL_PRINT, MONTH, NOT_RETURNED, OWN_CONF, OWN_SAVED, RETURNED, SRV_CONF, Rig,
                    draft, items, mail_items)


def _fw_of(tmp: Path, saved) -> dict[str, str]:
    """Строки `fw` блока, который шлюз собирает из `saved` (путь «туда»: форма — дело тела)."""
    other = Rig(tmp)
    other.scene.saved = saved
    other.session("ok", "")
    other.tick()
    return dict(keep.clean(other.scene.blocks()[-1]["items"]).fw)


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, (e.value.data or {}).get("why")


def test_the_asker_leads_the_two_copy_questions(rig):
    assert tuple(rig.asker().sections()) == ("keep_dev", "keep_same")
    assert rig.asker().pending() == []


# ── чистая установка того же устройства — молча ──────────────────────────────

def test_a_clean_install_of_the_same_device_takes_its_block_silently(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    it = items(SRV_CONF, fw, mail_items(draft("srv@example.org"), MAIL_PRINT))
    rig.open()
    rig.back(it, why="same", traffic=keep.Traffic(month=MONTH, rx=500, tx=600))
    s = rig.scene
    assert s.asked() == [], "тот же шлюз на чистой установке спросили"
    assert {k: s.conf[k] for k in SRV_CONF} == SRV_CONF, s.conf
    assert s.saved == OWN_SAVED, "правила SSH-доступа из копии не встали"
    assert s.box is not None and s.box.login == "srv@example.org" and s.memo.get("mail") == MAIL_PRINT
    assert s.calls("gwhost.month_merge") == [{"month": MONTH, "rx": 500, "tx": 600}]
    [ev] = rig.events.of(RETURNED)
    assert ev.fields["groups"] and set(ev.fields["groups"]) <= set(keep.KeepGroup.__args__), ev.fields
    assert ev.fields.get("at") == AT
    assert "keep_fw" in [a["why"] for a in s.calls("gwhost.reassert")], "файервол из копии без перевыставления"


def test_after_a_silent_return_the_own_block_goes_and_carries_the_returned_settings(rig):
    rig.open()
    rig.back(items(SRV_CONF), why="same")
    rig.tick()
    got = rig.scene.blocks()
    assert got and dict(keep.clean(got[-1]["items"]).conf) == SRV_CONF, got[-1:]


def test_a_block_differing_only_in_mail_names_only_the_mail_group(rig):
    rig.open()
    rig.back(items(mail=mail_items(draft("srv@example.org"))), why="same")
    [ev] = rig.events.of(RETURNED)
    assert list(ev.fields["groups"]) == ["mail"], ev.fields


# ── вопросы ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("why,section", [("device", "keep_dev")])
def test_a_block_of_another_device_is_asked_and_changes_nothing(rig, why, section):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    it = items(SRV_CONF)
    rig.back(it, why=why)
    assert rig.scene.asked() == [section]
    assert rig.pending() == [(section, keep.print_(it))]
    assert rig.scene.conf == OWN_CONF and rig.scene.calls("settings.kept_put") == []
    assert rig.scene.blocks() == [] and rig.events.of(RETURNED) == []


def test_the_same_device_touched_before_the_first_session_is_asked_its_own_question(rig):
    rig.scene.conf = {"app.gateway.temp_alert_c": 60}
    rig.open()
    rig.back(items(SRV_CONF), why="same")
    assert rig.scene.asked() == ["keep_same"]
    assert rig.scene.conf == {"app.gateway.temp_alert_c": 60}


def test_a_question_of_another_kind_replaces_the_previous_one(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    rig.back(items(SRV_CONF), why="device")
    rig.close()
    rig.open()
    newer = items({**SRV_CONF, "app.gateway.monitor_minutes": 7})
    rig.back(newer, why="same")
    assert rig.scene.asked() == ["keep_dev", "keep_same"], rig.scene.asked()
    assert rig.pending() == [("keep_same", keep.print_(newer))], "висят два вопроса о копии"


def test_the_same_block_again_does_not_ask_again(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    rig.back(items(SRV_CONF), why="device")
    rig.close()
    rig.open()
    rig.back(items(SRV_CONF), why="device", at="2026-01-11T03:00:00+03:00")
    assert rig.scene.asked() == ["keep_dev"], "тот же вопрос показан снова"
    assert rig.scene.blocks() == []


def test_a_block_equal_to_the_own_settings_asks_nothing(rig, tmp_path):
    other = Rig(tmp_path / "own")
    other.scene.conf = dict(OWN_CONF)
    own = other.synced()
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    rig.back(own, why="device")
    assert rig.scene.asked() == [], "спросили о копии, равной своим настройкам"


@pytest.mark.parametrize("reply", ["ok", "none"])
def test_a_question_the_server_dropped_is_dropped_and_the_own_block_goes(rig, reply):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    rig.back(items(SRV_CONF), why="device")
    rig.close()
    rig.session(reply, "")
    rig.tick()
    assert rig.asker().pending() == [], "вопрос, который сервер снял, висит"
    assert [s for s, _ in rig.scene.closed()] == ["keep_dev"], rig.scene.closed()
    assert rig.scene.blocks(), "после снятого вопроса своё не ушло"


def test_a_restart_keeps_the_question(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    it = items(SRV_CONF)
    rig.back(it, why="device")
    rig.restart()
    assert rig.pending() == [("keep_dev", keep.print_(it))]


def test_a_server_restored_from_a_copy_confirms_its_block_and_the_gateway_sends_its_own(rig):
    """После восстановления сервер держит блок из копии и отвечает на привет `keep_ok` с его отпечатком: шлюз ни о
    чём не спрашивает и шлёт свои настройки."""
    rig.scene.conf = dict(OWN_CONF)
    rig.session("ok", keep.print_(items(SRV_CONF)))
    rig.tick()
    assert rig.scene.asked() == [], "шлюз спросили о блоке из копии сервера"
    assert rig.scene.conf == OWN_CONF
    assert rig.scene.blocks() and dict(keep.clean(rig.scene.blocks()[-1]["items"]).conf) == OWN_CONF


@pytest.mark.parametrize("why,section", [("device", "keep_dev"), ("same", "keep_same")])
def test_a_new_join_command_takes_down_the_question_of_the_previous_server(rig, why, section):
    """Порт `gw.join.Past`: вопрос о блоке прежнего сервера снят как снятый сервером; повтор ничего не пишет."""
    from awgbot.agent.gw.keep import serves as keep_serves
    rig.scene.conf = {"app.gateway.temp_alert_c": 60} if why == "same" else dict(OWN_CONF)
    rig.open()
    rig.back(items(SRV_CONF), why=why)
    assert rig.scene.asked() == [section]
    past = keep_serves.Past(rig.api)
    past.forget()
    assert rig.asker().pending() == [], "вопрос прежнего сервера пережил новую команду"
    assert rig.scene.closed() == [(section, "server")], rig.scene.closed()
    past.forget()
    assert rig.scene.closed() == [(section, "server")], "снятие без вопроса что-то сказало"


# ── ответ человека ───────────────────────────────────────────────────────────

def test_taking_the_block_applies_it_closes_the_question_and_sends_the_result(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    it = items(SRV_CONF)
    rig.back(it, why="device", traffic=keep.Traffic(month=MONTH, rx=500, tx=600))
    got = rig.answer("keep_dev", keep.print_(it), True)
    assert isinstance(got, Answered) and got.accepted is True
    assert {k: rig.scene.conf[k] for k in SRV_CONF} == SRV_CONF
    assert ("keep_dev", "answered") in rig.scene.closed()
    assert rig.scene.calls("gwhost.month_merge"), "счёт месяца линка не продолжен"
    rig.tick()
    assert rig.scene.blocks() and dict(keep.clean(rig.scene.blocks()[-1]["items"]).conf)["app.gateway.monitor_minutes"] == 5


def test_keeping_own_settings_sends_them_and_is_not_asked_again(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    it = items(SRV_CONF)
    rig.back(it, why="device")
    got = rig.answer("keep_dev", keep.print_(it), False)
    assert got.accepted is False and rig.scene.conf == OWN_CONF
    rig.tick()
    assert rig.scene.blocks() and dict(keep.clean(rig.scene.blocks()[-1]["items"]).conf) == OWN_CONF
    rig.close()
    rig.open()
    rig.back(it, why="device")
    assert rig.scene.asked() == ["keep_dev"], "ответ «оставить своё» забыт"


def test_the_question_names_the_moment_of_the_block_and_the_source_server(rig):
    """Вопрос несёт поле `from` слова `keep_back` и сервер-источник."""
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    rig.back(items(SRV_CONF), why="device", frm="2025-12-30T04:00:00+03:00")
    [q] = rig.asker().pending()
    assert q.keep.backup_at is not None and q.keep.backup_at.startswith("2025-12-30"), q.keep
    assert q.keep.source == "srv-one" and q.keep.at is not None, q.keep


def test_an_answer_in_the_session_that_asked_sends_the_own_block_at_once(rig):
    """Сервер в этой сессии уже ответил на привет (его `keep_back` и повесил вопрос) — итог ответа уходит сразу, не
    дожидаясь такта."""
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    it = items(SRV_CONF)
    rig.back(it, why="device")
    rig.answer("keep_dev", keep.print_(it), False)
    assert rig.scene.blocks() and dict(keep.clean(rig.scene.blocks()[-1]["items"]).conf) == OWN_CONF


def test_an_answer_before_the_server_replies_in_a_new_session_waits_for_its_reply(rig):
    """Вопрос остался с прошлой сессии, а в новой сервер ещё не ответил на привет — своё не уходит до его ответа."""
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    it = items(SRV_CONF)
    rig.back(it, why="device")
    rig.close()
    rig.open()
    rig.answer("keep_dev", keep.print_(it), False)
    rig.tick()
    assert rig.scene.blocks() == [], "своё ушло до ответа сервера на привет"
    rig.ok("")
    assert rig.scene.blocks(), "после ответа сервера своё не ушло"


def test_an_answer_to_another_block_is_stale(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    rig.back(items(SRV_CONF), why="device")
    with pytest.raises(ApiError) as e:
        rig.answer("keep_dev", "fedcba9876543210", True)
    assert _why(e) == ("failed", "stale")
    assert rig.scene.conf == OWN_CONF


# ── сбой применения ничего не теряет ─────────────────────────────────────────

def test_a_setting_that_does_not_write_loses_nothing_and_sends_nothing(rig):
    rig.scene.kept_fail = "app.gateway.temp_alert_c"
    rig.open()
    rig.back(items(SRV_CONF), why="same")
    rig.tick()
    assert rig.scene.conf == {}, rig.scene.conf
    assert rig.scene.blocks() == [], "после сбоя своё ушло поверх копии сервера"
    [ev] = rig.events.of(NOT_RETURNED)
    assert ev.fields["reason"] == "settings", ev.fields
    assert rig.events.of(RETURNED) == []


def test_ssh_access_that_does_not_pass_rolls_the_settings_back(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    rig.scene.conf = {}
    rig.scene.fail["gwssh.saved_put"] = ApiError("invalid", {"field": "allow"})
    rig.open()
    rig.back(items(SRV_CONF, fw), why="same")
    rig.tick()
    assert rig.scene.conf == {}, f"настройки из копии остались после отказа SSH-доступа: {rig.scene.conf}"
    assert rig.scene.blocks() == []
    [ev] = rig.events.of(NOT_RETURNED)
    assert ev.fields["reason"] == "ssh", ev.fields


def test_a_mailbox_that_does_not_write_rolls_back_settings_and_access(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    rig.scene.fail["mail.put"] = ApiError("failed", {"why": "write"})
    rig.open()
    rig.back(items(SRV_CONF, fw, mail_items(draft("srv@example.org"))), why="same")
    rig.tick()
    assert rig.scene.conf == {} and rig.scene.saved != OWN_SAVED, (rig.scene.conf, rig.scene.saved)
    assert rig.scene.box is None and rig.scene.blocks() == []
    [ev] = rig.events.of(NOT_RETURNED)
    assert ev.fields["reason"] == "mail", ev.fields


def test_a_failed_take_keeps_the_question_and_the_server_block(rig):
    rig.scene.conf = dict(OWN_CONF)
    rig.open()
    it = items(SRV_CONF)
    rig.back(it, why="device")
    rig.scene.kept_fail = "app.gateway.temp_alert_c"
    with pytest.raises(ApiError) as e:
        rig.answer("keep_dev", keep.print_(it), True)
    assert _why(e) == ("failed", "keep_not_applied")
    assert rig.scene.conf == OWN_CONF
    assert rig.pending() == [("keep_dev", keep.print_(it))], "вопрос снят, хотя принять не удалось"
    rig.tick()
    assert rig.scene.blocks() == [], "блок сервера затёрт своим после неудачного «взять»"


def test_the_mail_password_reaches_neither_events_nor_refusals(rig):
    rig.scene.fail["mail.put"] = ApiError("failed", {"why": "write"})
    rig.open()
    it = items(mail=mail_items(draft("srv@example.org")))
    rig.back(it, why="device")
    with pytest.raises(ApiError) as e:
        rig.answer("keep_dev", keep.print_(it), True)
    told = repr([(x.kind, x.fields) for x in rig.events.emitted]) + repr(e.value.data)
    assert MAIL_PASSWORD not in told, "пароль ящика в событии или отказе"


# ── файервол ждёт обвязку ────────────────────────────────────────────────────

def test_a_firewall_that_waits_for_the_plumbing_is_finished_by_the_tick_once(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    rig.scene.reasserted = Reasserted(state="timeout")
    rig.open()
    rig.back(items(fw=fw), why="same")
    assert rig.api.state().fw_pending is True, "файервол записан, а отметка «ждёт обвязку» не стоит"
    rig.scene.reasserted = Reasserted(state="done")
    before = len(rig.scene.calls("gwhost.reassert"))
    rig.tick()
    whys = [a["why"] for a in rig.scene.calls("gwhost.reassert")[before:]]
    assert whys == ["keep_fw"], whys
    assert rig.api.state().fw_pending is False
    rig.tick()
    assert len(rig.scene.calls("gwhost.reassert")) == before + 1, "второй такт перевыставил обвязку снова"


def test_a_busy_plumbing_also_leaves_the_firewall_waiting(rig, tmp_path):
    fw = _fw_of(tmp_path / "fw", OWN_SAVED)
    rig.scene.fail["gwhost.reassert"] = ApiError("busy", {"why": "applying"})
    rig.open()
    rig.back(items(fw=fw), why="same")
    assert rig.api.state().fw_pending is True
    assert rig.scene.saved == OWN_SAVED, "занятая обвязка откатила записанный файервол"
