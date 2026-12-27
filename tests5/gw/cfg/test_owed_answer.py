"""Ответ, ждущий долга перевыставления обвязки: транзакция env + link упёрлась только в обвязку (отказ
перевыставления при пустом `changed` или «ещё применяет»), а долг потом снял такт — шлюз досказывает серверу
«применено» и закрывает итог у себя.

Цена ошибки: сервер держит отказ (или временный ответ) без причины — тревога «конфигурация неактуальна» без отбоя,
доставки, которые будит применённый `env`, не разбужены, пока документ не сменится по постороннему поводу; досказ за
прежний документ после ответа на новый заменяет на сервере запись ответа ответом на старый документ.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.gw.host.model import Applied
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.wire.gwchan import doc
from awgbot.proto.errors import ApiError


from ._make import APPLIED, ENV, document, link_conf, note_codes

NEW_LINK = doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))
DEBT = Applied(state="failed", changed=(), how=None, why="reassert", detail="DUMMY")
STILL = Applied(state="retry", changed=("ADMIN_IPS", "link"), how=None, why="still_applying")


def _owe(rig, d, outcome=DEBT):
    rig.scene.applied, rig.scene.owed = outcome, True
    ack = rig.send(d)
    assert ack is not None
    return ack


def _paid_tick(rig):
    """Такт после того, как долг снят: что ушло серверу этим тактом."""
    rig.scene.owed = False
    before = len(rig.scene.acks())
    rig.tick()
    return rig.scene.acks()[before:]


# ── досказ после отказа ──────────────────────────────────────────────────────
def test_a_paid_debt_answers_applied_once_and_closes_the_refusal(rig):
    d = document(link=NEW_LINK)
    ack = _owe(rig, d)
    assert set(ack.failed) == {"env"} and not ack.retry, ack
    rig.tick()
    assert len(rig.scene.acks()) == 1, "досказ при стоящем долге"
    [late] = _paid_tick(rig)
    assert (late.gen, late.hash, late.applied, late.failed, late.retry) == (d.gen, d.hash, ("env", "link"), {}, False)
    assert [note_codes(e.fields) for e in rig.events.of(APPLIED)][-1] == ["env_settled"]
    assert rig.events.of(APPLIED)[-1].fields["sections"] == []
    assert _paid_tick(rig) == [], "досказано дважды"
    assert len(rig.events.of(APPLIED)) == 2


def test_without_a_link_in_the_document_only_env_is_answered(rig):
    _owe(rig, document())
    [late] = _paid_tick(rig)
    assert late.applied == ("env",), late


def test_the_record_of_the_document_takes_the_answer(rig):
    d = document(link=NEW_LINK)
    _owe(rig, d)
    assert rig.api.document().gen == 0
    _paid_tick(rig)
    got = rig.api.document()
    assert (got.gen, got.digest) == (d.gen, d.hash) and got.at is not None
    assert {s.name: s.state for s in got.sections}["env"] == "applied"


def test_an_unknown_debt_waits_for_the_next_tick(rig):
    _owe(rig, document())
    rig.scene.fail["gwhost.owed"] = ApiError("unavailable", {})
    assert _paid_tick(rig) == []
    del rig.scene.fail["gwhost.owed"]
    assert len(_paid_tick(rig)) == 1


def test_the_memo_survives_a_restart(rig):
    d = document()
    _owe(rig, d)
    rig.restart()
    [late] = _paid_tick(rig)
    assert late.hash == d.hash


def test_no_memo_when_the_transaction_changed_something(rig):
    rig.scene.owed = True
    rig.scene.applied = Applied(state="failed", changed=("ADMIN_IPS",), how=None, why="reassert")
    rig.send(document(env={**ENV, "ADMIN_IPS": "192.0.2.77"}))
    assert _paid_tick(rig) == [], "отказ с переписанными строками досказан как «применено»"


# ── когда памятка уходит ─────────────────────────────────────────────────────
def test_a_document_with_another_print_drops_the_memo_even_on_a_temporary_path(rig):
    _owe(rig, document())
    rig.scene.phase = "pairing"                         # ответ «занято сопряжением» — хост не читается вовсе
    ack = rig.send(document(gen=8, env={**ENV, "ADMIN_IPS": "192.0.2.77"}))
    assert ack is not None and ack.retry
    assert _paid_tick(rig) == [], "досказ за прежний документ после слова о новом"


def test_a_temporary_answer_on_the_same_document_keeps_the_memo(rig):
    d = document()
    _owe(rig, d)
    rig.scene.applied = Applied(state="retry", changed=(), how=None, why="busy")
    assert rig.send(d).retry
    [late] = _paid_tick(rig)
    assert late.hash == d.hash and late.applied == ("env",)


def test_a_final_answer_on_the_same_document_without_debt_drops_the_memo(rig):
    d = document()
    _owe(rig, d)
    rig.scene.applied = Applied(state="ok", changed=(), how="unchanged")
    rig.send(d)
    assert _paid_tick(rig) == []


def test_another_failed_section_keeps_the_applied_generation(rig):
    """Отказавший раздел, кроме досказанных, остаётся — номер и отпечаток применённого документа не сдвигаются."""
    rig.scene.fail["settings.fed_put"] = ApiError("failed", {"why": "write"})
    d = document(watch={**rig.scene.watch, "app.gateway.monitor_minutes": 5})
    _owe(rig, d)
    _paid_tick(rig)
    got = rig.api.document()
    assert got.gen == 0 and {s.name: s.state for s in got.sections}["env"] == "applied", got


# ── «ещё применяет» ──────────────────────────────────────────────────────────
def test_still_applying_is_answered_with_the_usual_head_once_the_debt_is_paid(rig):
    d = document(link=NEW_LINK)
    ack = _owe(rig, d, STILL)
    assert ack.retry and rig.events.of(APPLIED) == []
    [late] = _paid_tick(rig)
    assert (late.applied, late.retry, late.failed) == (("env", "link"), False, {}), late
    [ev] = rig.events.of(APPLIED)
    assert (ev.fields["sections"], ev.fields["notes"]) == (["admin_ips", "link"], [])


def test_still_applying_with_nothing_changed_is_answered_silently(rig):
    _owe(rig, document(), Applied(state="retry", changed=(), how=None, why="still_applying"))
    assert len(_paid_tick(rig)) == 1
    assert rig.events.of(APPLIED) == []


def test_other_temporary_answers_leave_no_memo(rig):
    for why in ("busy", "unknown"):
        _owe(rig, document(), Applied(state="retry", changed=("ADMIN_IPS",), how=None, why=why))  # type: ignore[arg-type]
        assert _paid_tick(rig) == [], why


# ── порядок ответов ──────────────────────────────────────────────────────────
def _apply_by(rig, fn):
    """Транзакция env + link идёт через `fn` (с журналом сцены)."""
    rig.scene.gwhost.reset("apply")
    rig.scene._on(rig.scene.gwhost, "gwhost", "apply", fn)


def test_a_tick_during_a_new_document_does_not_answer_for_the_old_one(rig):
    """Шаг такта пришёлся на применение нового документа: досказа нет ни тогда, ни после."""
    old, new = document(), document(gen=8, env={**ENV, "ADMIN_IPS": "192.0.2.77"})
    _owe(rig, old)
    rig.scene.owed = False
    real = rig.scene._apply

    def apply_with_tick(env, link):
        rig.tick()
        return real(env, link)
    rig.scene.applied = Applied(state="ok", changed=("ADMIN_IPS",), how="restart")
    _apply_by(rig, apply_with_tick)
    rig.send(new)
    rig.tick()
    assert [a.hash for a in rig.scene.acks()] == [old.hash, new.hash]


def test_two_threads_answer_in_order(rig):
    """Применение идёт в потоке канала, такт — в потоке монитора: такт не ждёт и не досказывает за прежний."""
    old, new = document(), document(gen=8, env={**ENV, "ADMIN_IPS": "192.0.2.77"})
    _owe(rig, old)
    rig.scene.owed = False
    inside, go = threading.Event(), threading.Event()
    real = rig.scene._apply

    def slow(env, link):
        inside.set()
        assert go.wait(10)
        return real(env, link)
    rig.scene.applied = Applied(state="ok", changed=("ADMIN_IPS",), how="restart")
    _apply_by(rig, slow)
    t = threading.Thread(target=rig.send, args=(new,))
    t.start()
    assert inside.wait(10)
    rig.tick()                                          # не ждёт замка и ничего не ставит
    go.set()
    t.join(10)
    rig.tick()
    assert [a.hash for a in rig.scene.acks()] == [old.hash, new.hash]


def test_a_new_document_waits_until_the_late_answer_is_queued(rig):
    """Досказ снял памятку и ставит ответ, а поток канала тем временем принял новый документ: ответ на новый встаёт
    в очередь после досказа. Отрицание (поток канала не дошёл до транзакции) — ожиданием с коротким сроком."""
    old, new = document(), document(gen=8, env={**ENV, "ADMIN_IPS": "192.0.2.77"})
    _owe(rig, old)
    rig.scene.owed = False
    rig.scene.applied = Applied(state="ok", changed=("ADMIN_IPS",), how="restart")
    queued: list[int] = []
    answered = threading.Event()
    threads: list[threading.Thread] = []

    def queue(kind, body):
        if not threads:
            t = threading.Thread(target=rig.send, args=(new,))
            threads.append(t)
            t.start()
            answered.wait(0.3)                          # с замком поток канала до ответа не дойдёт
        else:
            answered.set()
        queued.append(int(body["gen"]))
    rig.scene.channel.reset("queue")
    rig.scene._on(rig.scene.channel, "channel", "queue", queue)
    rig.tick()
    threads[0].join(10)
    assert queued == [old.gen, new.gen], "ответ на новый документ ушёл раньше досказа за прежний"


# ── отказ очереди, отказ проверки, «ещё применяет» поверх отказа ────────────
@pytest.mark.parametrize("err", [WriteBusy(), ApiError("unavailable", {})], ids=["write_busy", "refused"])
def test_a_refused_queue_keeps_the_memo_for_the_next_tick(rig, err):
    d = document()
    _owe(rig, d)
    rig.scene.owed = False
    rig.scene.fail["channel.queue"] = err
    if isinstance(err, WriteBusy):
        with pytest.raises(WriteBusy):
            rig.tick()
    else:
        rig.tick()
    del rig.scene.fail["channel.queue"]
    [late] = _paid_tick(rig)
    assert (late.hash, late.applied) == (d.hash, ("env",)), "досказ потерян: памятка снята до постановки ответа"
    assert [note_codes(e.fields) for e in rig.events.of(APPLIED)].count(["env_settled"]) == 1


def test_a_check_refusal_of_the_same_document_drops_the_memo(rig):
    d = document(link=NEW_LINK)
    _owe(rig, d)
    rig.scene.lan_nets = (ENV["CLIENT_SUBNET"],)          # стоящее сменилось — тот же документ проверку не проходит
    ack = rig.send(d)
    assert ack is not None and "*" in ack.failed and not ack.retry, ack
    assert _paid_tick(rig) == [], "«применено» по отвергнутому документу"


def test_still_applying_over_a_refusal_keeps_the_refusal_memo(rig):
    d = document(link=NEW_LINK)
    _owe(rig, d)
    before = {s.name: s.state for s in rig.api.document().sections}
    _owe(rig, d, Applied(state="retry", changed=(), how=None, why="still_applying"))
    [late] = _paid_tick(rig)
    assert late.applied == ("env", "link"), late
    assert note_codes(rig.events.of(APPLIED)[-1].fields) == ["env_settled"], "отказ у человека остался без закрытия"
    after = {s.name: s.state for s in rig.api.document().sections}
    assert set(after) == set(before) and after["env"] == "applied", (before, after)


def test_what_the_first_pass_changed_is_told_when_the_repeat_comes_before_the_tick(rig):
    """Повтор того же документа опередил такт: менять ему нечего, а о сменённом первым проходом ещё не сказано."""
    d = document(link=NEW_LINK)
    _owe(rig, d, STILL)
    assert rig.events.of(APPLIED) == []
    rig.scene.applied, rig.scene.owed = Applied(state="ok", changed=(), how=None), False
    rig.send(d)
    told = [s for e in rig.events.of(APPLIED) for s in e.fields["sections"]]
    assert {"admin_ips", "link"} <= {str(s).lower() for s in told}, told
    assert _paid_tick(rig) == []
