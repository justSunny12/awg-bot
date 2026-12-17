"""«Молча или вопрос» по разделам с памяткой (`gw/cfg/model.py`; порт `gw.ask.Asker`): администратор, аплинк
(почта вопросом не бывает — `test_mail_watch.py`); ответ человека на шлюзе, «оставить своё» по отпечатку, вопрос,
потерявший смысл, перезапуск.

Цена ошибки: чужой аккаунт становится администратором шлюза молча по документу сервера; новый конфиг аплинка
ставится без человека при живом аплинке — шлюз теряет выход наружу; «оставить своё» забывается и вопрос приходит на
каждом документе; вопрос висит после ручной правки и «Применить» затирает поправленное; висящий вопрос пропадает с
перезапуском агента — сервер вечно показывает «ждёт решения на шлюзе».
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.ask.model import Answered
from awgbot.agent.gw.host.model import UplinkPut
from awgbot.agent.wire.gwchan import doc, prints
from awgbot.proto.errors import ApiError

from ._make import (ADMIN, ADMIN2, APPLIED, MAIL_PASSWORD, MOVED_UPLINK, STANDING_UPLINK, UP_FAILED, Rig, document,
                    draft_of, mail, uplink)


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, (e.value.data or {}).get("why")


def _pending(rig: Rig) -> list[tuple[str, str]]:
    return [(q.section, q.server_print) for q in rig.asker().pending()]


# ── порт вопросов ────────────────────────────────────────────────────────────

def test_the_asker_leads_the_uplink_and_admin_questions(rig):
    assert tuple(rig.asker().sections()) == ("uplink", "admin")


def test_nothing_hangs_before_any_document(rig):
    assert rig.asker().pending() == []


@pytest.mark.parametrize("section", ["uplink", "admin", "mail"])
def test_an_answer_without_a_question_is_stale(rig, section):
    with pytest.raises(ApiError) as e:
        rig.answer(section, "0123456789abcdef", True)
    assert _why(e) == ("failed", "stale")
    assert rig.scene.writes() == []


# ── администратор ────────────────────────────────────────────────────────────

def test_the_same_admin_descriptor_is_applied_without_a_question(rig):
    ack = rig.send(document(admin=ADMIN))
    assert rig.scene.calls("identity.admin_put") == [] and rig.scene.asked() == []
    assert ack is not None and "admin" in ack.applied, ack


def test_a_different_admin_is_never_applied_silently(rig):
    ack = rig.send(document(admin=ADMIN2))
    assert rig.scene.calls("identity.admin_put") == [], "администратор сменён молча документом сервера"
    assert ack is not None and ack.wait == {"admin": prints.admin_print(ADMIN2)}, ack
    assert rig.scene.asked() == ["admin"]


def test_an_admin_without_telegram_bindings_is_asked_too(rig):
    """Молча — никогда, и когда привязок Telegram у администратора ещё нет."""
    rig.scene.admin_subjects = ()
    ack = rig.send(document(admin=ADMIN))
    assert rig.scene.calls("identity.admin_put") == [] and rig.scene.asked() == ["admin"]
    assert ack is not None and "admin" in ack.wait


def test_neither_repeats_nor_ticks_apply_the_admin_without_an_answer(rig):
    for gen in (1, 2, 3):
        rig.send(document(gen=gen, admin=ADMIN2, server=doc.ServerSec(name=f"srv-{gen}")))
        rig.tick(seconds=3600)
    assert rig.scene.calls("identity.admin_put") == []


def test_accepting_the_admin_replaces_the_telegram_bindings_by_the_descriptor(rig):
    rig.send(document(gen=4, admin=ADMIN2))
    got = rig.answer("admin", prints.admin_print(ADMIN2), True)
    assert got.accepted is True
    [call] = rig.scene.calls("identity.admin_put")
    assert [(b.provider, b.subject) for b in call["bindings"]] == [("telegram", "100000002")], call
    assert rig.scene.admin_subjects == ("100000002",)
    assert ("admin", "answered") in rig.scene.closed()
    assert "admin" in rig.scene.acks()[-1].applied


def test_an_account_bound_elsewhere_fails_the_answer_and_the_question_stays(rig):
    rig.send(document(admin=ADMIN2))
    rig.scene.fail["identity.admin_put"] = ApiError("failed", {"why": "bound_elsewhere", "participant": 7})
    with pytest.raises(ApiError) as e:
        rig.answer("admin", prints.admin_print(ADMIN2), True)
    assert _why(e) == ("failed", "bound_elsewhere")
    assert ("admin", prints.admin_print(ADMIN2)) in _pending(rig), "вопрос снят, хотя принять не удалось"


def test_a_document_without_the_admin_section_drops_the_admin_question(rig):
    rig.send(document(gen=1, admin=ADMIN2))
    rig.send(document(gen=2))
    assert ("admin", "server") in rig.scene.closed()
    assert rig.asker().pending() == []


# ── аплинк ───────────────────────────────────────────────────────────────────

def test_the_standing_uplink_is_the_same_and_touches_nothing(rig):
    ack = rig.send(document(uplink=STANDING_UPLINK))
    assert [w for w in rig.scene.writes() if w.startswith("gwhost.uplink")] == []
    assert ack is not None and "uplink" in ack.applied and rig.scene.asked() == []


def test_only_new_recognition_keys_are_put_silently(rig):
    """Конфиг тот же, сменился прежний ключ признания (окно переезда) — молча, без транзакции аплинка."""
    new = uplink(prev=uplink(twin=True).pubkey)
    ack = rig.send(document(uplink=new))
    [call] = rig.scene.calls("gwhost.uplink_keys_put")
    assert call["up"].prev_pubkey == new.prev_pubkey
    assert rig.scene.calls("gwhost.uplink_put") == [] and rig.scene.asked() == []
    assert ack is not None and "uplink" in ack.applied, ack


def test_busy_recognition_keys_ask_the_server_to_repeat(rig):
    """Обвязка занята, пока пишутся только ключи признания: раздел не «отвергнут» и вопроса нет, а ответ с `retry` —
    сервер повторит тот же документ, а не будет ждать нового расхождения снимка."""
    rig.scene.keys_put = UplinkPut(state="applied")
    rig.scene.fail["gwhost.uplink_keys_put"] = ApiError("busy", {"why": "applying"})
    new = uplink(prev=uplink(twin=True).pubkey)
    ack = rig.send(document(uplink=new))
    assert ack is not None, "ответа нет"
    assert ack.retry is True and ack.failed.get("uplink") is not None and ack.failed["uplink"].c == "busy", ack
    assert "uplink" not in ack.applied and ack.wait == {}, ack
    assert rig.scene.asked() == [], "занятая обвязка превратилась в вопрос человеку"
    assert rig.events.kinds() == [], f"временный отказ рассказан человеку: {rig.events.kinds()}"


def test_a_new_uplink_waits_for_the_human_and_touches_nothing(rig):
    ack = rig.send(document(uplink=MOVED_UPLINK))
    assert [w for w in rig.scene.writes() if w.startswith("gwhost.uplink")] == []
    assert ack is not None and ack.wait == {"uplink": prints.uplink_print(MOVED_UPLINK)}, ack
    assert rig.scene.asked() == ["uplink"]
    assert _pending(rig) == [("uplink", prints.uplink_print(MOVED_UPLINK))]


def test_accepting_the_uplink_runs_the_transaction_and_answers_the_server(rig):
    rig.send(document(gen=6, uplink=MOVED_UPLINK))
    got = rig.answer("uplink", prints.uplink_print(MOVED_UPLINK), True)
    assert got.accepted is True
    [call] = rig.scene.calls("gwhost.uplink_put")
    assert prints.uplink_print(call["up"]) == prints.uplink_print(MOVED_UPLINK)
    ack = rig.scene.acks()[-1]
    assert "uplink" in ack.applied and ack.gen == 6 and ack.wait == {}, ack
    assert ("uplink", "answered") in rig.scene.closed()


@pytest.mark.parametrize("state,why", [("refused", "uplink_refused"), ("reverted", "uplink_reverted"),
                                       ("revert_failed", "uplink_revert_failed"),
                                       ("revert_pending", "uplink_revert_pending")])
def test_an_accepted_uplink_that_did_not_stand_fails_the_answer_with_its_code(rig, state, why):
    rig.send(document(uplink=MOVED_UPLINK))
    rig.scene.up_put = UplinkPut(state=state, why="DUMMY", detail="DUMMY")      # type: ignore[arg-type]
    with pytest.raises(ApiError) as e:
        rig.answer("uplink", prints.uplink_print(MOVED_UPLINK), True)
    assert _why(e) == ("failed", why)


def test_a_failed_apply_of_the_human_closes_the_question_tells_the_server_and_emits_nothing(rig):
    """«Применить» не встало по существу: вопрос отслужил (прежний на месте или новый не поднялся), серверу — отказ по
    разделу на документ, который спросил; человеку итог — отказом операции, без события аварийного правила."""
    rig.send(document(gen=5, uplink=MOVED_UPLINK))
    rig.scene.up_put = UplinkPut(state="reverted", why="DUMMY")
    with pytest.raises(ApiError):
        rig.answer("uplink", prints.uplink_print(MOVED_UPLINK), True)
    assert ("uplink", "answered") in rig.scene.closed() and _pending(rig) == []
    ack = rig.scene.acks()[-1]
    assert ack.gen == 5 and ack.failed.get("uplink") is not None and ack.failed["uplink"].c == "uplink_down", ack
    assert rig.events.of(UP_FAILED) == [], rig.events.kinds()


def test_without_any_uplink_a_gateway_not_joined_by_command_is_asked(rig):
    """Заглушки у аплинка нет: аплинка нет, а шлюз не подключали командой, — вопрос, а не «молча»."""
    s = rig.scene
    s.up, s.fresh = None, False
    ack = rig.send(document(uplink=MOVED_UPLINK))
    assert s.calls("gwhost.uplink_put") == [], "аплинк поставлен без человека"
    assert ack is not None and ack.wait == {"uplink": prints.uplink_print(MOVED_UPLINK)}, ack
    assert s.asked() == ["uplink"]


def test_a_busy_plumbing_leaves_the_uplink_question_and_answers_busy(rig):
    rig.send(document(uplink=MOVED_UPLINK))
    rig.scene.fail["gwhost.uplink_put"] = ApiError("busy", {"why": "applying"})
    with pytest.raises(ApiError) as e:
        rig.answer("uplink", prints.uplink_print(MOVED_UPLINK), True)
    assert _why(e) == ("busy", "applying")
    assert _pending(rig) == [("uplink", prints.uplink_print(MOVED_UPLINK))], "занятая обвязка сняла вопрос"


def test_keeping_the_own_uplink_is_remembered_for_this_server_value(rig):
    rig.send(document(gen=1, uplink=MOVED_UPLINK))
    rig.answer("uplink", prints.uplink_print(MOVED_UPLINK), False)
    assert rig.declined("uplink") == prints.uplink_print(MOVED_UPLINK)
    ack = rig.send(document(gen=2, uplink=MOVED_UPLINK, server=doc.ServerSec(name="srv-one")))
    assert rig.scene.asked() == ["uplink"] and ack is not None
    assert ack.declined == {"uplink": prints.uplink_print(MOVED_UPLINK)} and ack.wait == {}, ack
    assert rig.scene.calls("gwhost.uplink_put") == []


def test_a_hand_edit_of_the_uplink_withdraws_the_question_on_the_tick(rig):
    rig.send(document(uplink=MOVED_UPLINK))
    rig.scene.up = uplink("wg3.example.org:43125")
    rig.tick()
    assert ("uplink", "hand") in rig.scene.closed(), rig.scene.closed()
    assert rig.asker().pending() == [] and rig.declined("uplink") == ""


# ── перезапуск и секреты ─────────────────────────────────────────────────────

def test_a_restart_keeps_the_hanging_question_the_memo_and_the_decline(rig):
    d = document(gen=3, admin=ADMIN2, uplink=MOVED_UPLINK)
    rig.send(d)
    rig.answer("admin", prints.admin_print(ADMIN2), False)
    rig.restart()
    assert _pending(rig) == [("uplink", prints.uplink_print(MOVED_UPLINK))], "висящий вопрос пропал с перезапуском"
    got = rig.api.document()
    assert (got.gen, got.digest) == (3, d.hash), got
    assert rig.declined("admin") == prints.admin_print(ADMIN2)
    asked = list(rig.scene.asked())
    rig.send(d)
    assert rig.scene.asked() == asked, "тот же документ после перезапуска задал вопрос заново"


def test_the_waiting_uplink_is_applied_from_the_memo_after_a_restart(rig):
    rig.send(document(uplink=MOVED_UPLINK))
    rig.restart()
    rig.answer("uplink", prints.uplink_print(MOVED_UPLINK), True)
    [call] = rig.scene.calls("gwhost.uplink_put")
    assert call["up"].conf.strip() and prints.uplink_print(call["up"]) == prints.uplink_print(MOVED_UPLINK)


def test_secrets_of_a_document_reach_neither_events_nor_refusals(rig):
    rig.scene.box = draft_of(mail(login="own@example.org"))
    rig.send(document(mail=mail(), uplink=MOVED_UPLINK, env={"CLIENT_SUBNET": "bad"}))
    rig.send(document(gen=8, mail=mail(), uplink=MOVED_UPLINK))
    told = repr([(e.kind, e.fields) for e in rig.events.emitted])
    assert MAIL_PASSWORD not in told and "PrivateKey" not in told, told
    with pytest.raises(ApiError) as e:
        rig.answer("uplink", "0123456789abcdef", True)
    assert MAIL_PASSWORD not in repr(e.value.data) and "PrivateKey" not in repr(e.value.data)
