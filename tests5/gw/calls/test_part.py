"""Вызов агента шлюза через сервер, сторона шлюза: кто вправе, где исполняется, как уходит ответ.

Цена ошибки: сервер шлёт шлюзу нажатия от имени человека, а шлюз проверить нажатие не может. Вызов без актора, от
имени цикла интерфейса или терминала, от человека, который шлюзу не администратор, отдал бы серверу (или тому, кто
им притворился) действия шлюза над SSH-доступом и файерволом. Ответ на действие, которое рвёт связь под собой,
пропал бы вместе с сессией; повтор того же нажатия исполнил бы действие второй раз; длинное действие в обработчике
слов держало бы документ и ключи; вызов в сессии сопряжения исполнился бы до того, как шлюз узнал сервер.
"""
from __future__ import annotations

import json

from awgbot.agent.wire.gwchan.calls import RPC_MAX

from ._kit import ADMIN, CID, WAIT_S, Rig, USER_ID, req


def _err(resp: dict) -> tuple[str, str | None]:
    return resp["error"]["message"], (resp["error"].get("data") or {}).get("why")


# ── кто вправе ──────────────────────────────────────────────────────────────

def test_a_call_from_the_administrator_runs_and_answers_under_its_number():
    r = Rig()
    r.call(req("t.bump", idem="k1"))
    how, resp = r.answer()
    assert (resp["id"], resp["result"]) == (1, 1)
    assert r.wire.sent[0][2]["id"] == CID, "ответ ушёл не под номером вызова"
    assert r.t.bumps == 1


def test_a_call_without_an_actor_is_refused_and_not_run():
    r = Rig()
    r.call(req("t.bump", actor=None, idem="k1"))
    assert _err(r.answer()[1]) == ("denied", "actor")
    assert r.t.bumps == 0 and r.spy.reached == 0


def test_a_call_from_the_interface_loop_or_the_terminal_is_refused_and_not_run():
    """Правило акторов стенда пускает их — отказ даёт сама часть."""
    r = Rig()
    for n, actor in enumerate(("adapter:telegram", "cli:root", "telegram:"), start=1):
        r.call(req("t.bump", actor=actor, idem=f"k{n}"))
        assert _err(r.answer(n)[1]) == ("denied", "actor"), actor
    assert r.t.bumps == 0 and r.spy.reached == 0


def test_a_person_who_is_not_the_administrator_here_is_refused():
    r = Rig()
    r.call(req("t.look", actor=f"telegram:{USER_ID}"))
    r.call(req("t.look", actor="telegram:999"))
    assert _err(r.answer(1)[1]) == ("denied", "role")
    assert _err(r.answer(2)[1]) == ("denied", "role")
    assert r.spy.reached == 0


def test_an_operation_with_a_descriptor_is_refused_before_the_dispatcher():
    """Дескриптор по каналу не передать — отказ даёт сама часть, до диспетчера."""
    r = Rig()
    r.call(req("t.take", idem="k1"))
    assert _err(r.answer()[1]) == ("invalid", "fd_signature")
    assert r.t.bumps == 0 and r.spy.reached == 0


def test_an_operation_the_class_does_not_have_is_unknown():
    r = Rig()
    r.call(req("t.nothing"))
    assert _err(r.answer()[1])[0] == "unknown_op"


# ── ответ ───────────────────────────────────────────────────────────────────

def test_the_answer_to_an_action_must_arrive_and_to_a_read_may_be_lost():
    r = Rig()
    r.call(req("t.bump", idem="k1"))
    assert r.answer(1)[0] == "queue", "ответ на действие ушёл словом, которое теряется с сессией"
    r.call(req("t.look"))
    assert r.answer(2)[0] == "send"


def test_a_refused_action_was_not_run_and_its_answer_is_an_ordinary_word():
    r = Rig()
    r.call(req("t.bump", actor=None, idem="k1"))
    assert r.answer()[0] == "send"


def test_a_repeat_with_the_same_key_gets_the_first_outcome_and_does_not_run_again():
    r = Rig()
    r.call(req("t.bump", idem="same", ident=1))
    first = r.answer(1)[1]
    r.call(req("t.bump", idem="same", ident=2))
    second = r.answer(2)[1]
    assert r.t.bumps == 1, "повтор тем же ключом исполнил действие второй раз"
    assert (first["result"], second["result"]) == (1, 1)


def test_a_notification_runs_and_gets_no_answer():
    r = Rig()
    r.call(req("t.bump", ident=None))
    r.call(req("t.look", ident=5))
    assert r.answer(1)[1]["id"] == 5
    assert len(r.wire.sent) == 1 and r.t.bumps == 1


def test_a_batch_goes_back_as_one_word_with_the_refused_inside():
    r = Rig()
    r.call([req("t.look", ident=1), req("t.look", actor=f"telegram:{USER_ID}", ident=2)])
    how, resp = r.answer()
    by_id = {x["id"]: x for x in resp}
    assert by_id[1]["result"] == 7 and _err(by_id[2]) == ("denied", "role")
    assert how == "send"


def test_a_batch_with_an_action_must_arrive():
    r = Rig()
    r.call([req("t.look", ident=1), req("t.bump", ident=2, idem="b")])
    assert r.answer()[0] == "queue"


def test_an_answer_over_the_limit_is_refused_whole_not_cut():
    r = Rig()
    r.t.size = RPC_MAX
    r.call(req("t.big"))
    resp = r.answer()[1]
    assert resp["id"] == 1 and resp["error"]["message"] == "limit"


def test_a_line_that_is_not_a_request_is_a_frame_refusal():
    r = Rig()
    r.call("{")
    assert r.answer()[1]["error"]["message"] == "parse"


def test_without_the_dispatcher_the_call_is_refused_as_closing():
    r = Rig(plugged=False)
    r.call(req("t.look"))
    assert _err(r.answer()[1]) == ("unavailable", "closing")


# ── где исполняется ─────────────────────────────────────────────────────────

def test_a_long_call_does_not_hold_the_words_of_the_session():
    r = Rig()
    r.call(req("t.slow", idem="s"))                   # обработчик слова вернулся сразу — иначе тест стоял бы здесь
    assert r.t.slow_in.wait(WAIT_S)
    r.call(req("t.look", ident=2))
    how, resp = r.answer(1)
    assert resp["id"] == 2, "чтение ждало длинного действия"
    r.t.slow_go.set()
    assert r.answer(2)[1]["id"] == 1


def test_over_the_share_and_its_queue_the_call_is_busy():
    r = Rig(share=1, queue=1)
    r.call(req("t.slow", idem="s"))
    assert r.t.slow_in.wait(WAIT_S)
    r.call(req("t.look", ident=2))                    # ждёт
    r.call(req("t.look", ident=3))                    # сверх
    how, resp = r.answer(1)
    assert resp["id"] == 3 and _err(resp) == ("busy", "executor")
    r.t.slow_go.set()
    assert r.wire.wait(3)


# ── сессия сопряжения ───────────────────────────────────────────────────────

def test_a_call_outside_an_ordinary_session_is_not_run():
    """Сессия сопряжения `opened` не зовёт: часть её не видит открытой."""
    r = Rig(opened=False)
    r.call(req("t.bump", idem="k1"))
    r.part.opened(None)                               # type: ignore[arg-type]
    r.call(req("t.look", ident=2))
    assert r.answer(1)[1]["id"] == 2
    assert r.t.bumps == 0 and len(r.wire.sent) == 1


def test_after_the_session_closed_calls_are_not_taken():
    r = Rig()
    r.part.closed()
    r.call(req("t.bump", idem="k1"))
    r.part.opened(None)                               # type: ignore[arg-type]
    r.call(req("t.look", ident=2))
    assert r.wire.wait(1) and json.loads(r.wire.sent[0][2]["resp"])["id"] == 2
    assert r.t.bumps == 0
