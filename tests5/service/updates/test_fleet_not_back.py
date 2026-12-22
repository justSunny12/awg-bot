"""Шлюз не вернулся на прежнюю версию после хода: откат удержания, сданный вне хода, — по сроку или ответом
«откат не удался» — одно событие администратору на команду, только на переходе записи и только о последнем ходе;
строка журнала службы на том же переходе; «🔁 Повторить» под событием — новый ход к выпуску из самого события
(`fleet_start`), а не «последний ход, каким бы он ни был». Запоздалый ответ вперёд после суждения об откате
записи не трогает; ответ «откат не удался» без причины — причина `gateway` без кода.

Цена ошибки: шлюз остаётся на новой версии, остальные на прежней, а администратор об этом не знает (так молчал
4.2.0); или слово повторяется на каждый поздний ответ, или тревога «не вернулся» приходит о ходе, который сменился
другим и мог пройти; кнопка под старым сообщением заводит второй ход или ведёт обновление к цели, которой
администратор не видел; повторная доставка ответов после обрыва сессии стирает суждение и повторяет слово.
"""
from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from awgbot.agent.serve import ACTORS, CLASSES
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import CHANGED
from awgbot.agent.updates.store import RUN, Store
from awgbot.proto import events as ev
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError
from awgbot.proto.events_load import catalog
from awgbot.proto.idem import MemoryIdem
from awgbot.proto.transport.inproc import InProc
from tests5.kit import T0

from ._make import NEWER, NEWEST, OLDER, VERSION, Gw, code, moment, rider, upd_ack

JOB = "updates.fleet"
KIND = ev.evt_gateway_revert_failed
FAIL = {"c": "install", "d": "DUMMY installer said no"}
LONG_AGO = T0 - timedelta(hours=1)


def _fleet(make, *gws: Gw):
    u = make(*gws)
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    return u


def _after_run(make, *, minutes: int = 31, run_id: str = "r1"):
    """Ход r1 до NEWER откачен; шлюз 1 (давно на связи) на NEWER, ему сдан откат удержания `minutes` минут назад.
    `run_id` — номер последнего хода (другой — ход r1 сменился другим)."""
    u = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO))
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {"id": run_id, "tag": "v" + NEWER, "prev": "v" + VERSION, "state": "rolled_back",
                         "steps": [["gw", 1, "v" + NEWER]], "undo": 0, "revert_failed": [], "failed_on": 1,
                         "reason": ""})
    store.gw_put(1, {"id": "c1", "run": "r1", "why": "fleet", "target": "v" + NEWER, "prev": "v" + VERSION,
                     "state": "reverting", "hold": True, "pending": "",
                     "at": moment(T0 - timedelta(minutes=minutes))})
    return u, store


def _told(u) -> list:
    return u.st.events.of(KIND)


def _answer(u, state: str, why=None) -> None:
    upd_ack(u.st, 1, {"id": "c1"}, state, version=NEWER, why=why)


# ── одно слово на команду отката ─────────────────────────────────────────────

def test_a_revert_after_the_run_silent_past_the_term_is_told_once(make):
    u, _store = _after_run(make)
    u.st.tick(JOB)
    told = _told(u)
    assert len(told) == 1, "шлюз не вернулся после хода — администратору ни слова"
    f = told[0].fields
    assert f["slot"]["id"] == 1 and f["version"] == NEWER and f["prev"] == VERSION
    assert f["reason"] == "gw_revert_no_answer" and "code" not in f
    for _ in range(40):
        u.st.clock.shift(minutes=1)
        u.st.tick(JOB)
    assert len(_told(u)) == 1, "слово «не вернулся» повторено тактами"


@pytest.mark.parametrize("why, want", [({"c": "revert"}, ("revert", None)), ({"c": "busy"}, ("busy", None)),
                                       ({"c": "host", "d": "DUMMY system said no"}, ("host", "DUMMY system said no"))])
def test_an_answer_revert_failed_after_the_run_is_told_with_the_code_of_the_gateway(make, why, want):
    u, store = _after_run(make, minutes=1)
    _answer(u, "revert_failed", why)
    told = _told(u)
    assert len(told) == 1, "ответ «откат не удался» после хода — администратору ни слова"
    f = told[0].fields
    assert (f["reason"], f.get("code"), f.get("os")) == ("gateway", *want)
    assert "key" not in f and "generation" not in f
    u.st.tick(JOB)
    assert u.p.fleet.words("upd_revert") == [] and not store.gw(1)["hold"], "рассуженный откат повторён"


def test_a_gateway_revert_failure_after_the_run_carries_reason_data(make):
    u, _store = _after_run(make, minutes=1)
    _answer(u, "revert_failed", {"c": "generation", "k": "v5.0.0", "n": 3})
    (said,) = _told(u)
    assert (said.fields["key"], said.fields["generation"]) == ("v5.0.0", 3)


def test_the_term_then_a_late_answer_is_one_word_and_the_record_takes_the_answer(make):
    u, store = _after_run(make)
    u.st.tick(JOB)
    _answer(u, "revert_failed", {"c": "revert"})
    assert len(_told(u)) == 1, "поздний ответ после суждения по сроку сказан вторым словом"
    err = store.gw(1)["error"]
    assert (err["why"], err.get("code")) == ("gateway", "revert"), "причина в записи шлюза не из его ответа"


def test_an_answer_without_a_reason_is_the_gateway_without_a_code(make):
    u, _store = _after_run(make, minutes=1)
    _answer(u, "revert_failed")
    [e] = _told(u)
    assert e.fields["reason"] == "gateway" and "code" not in e.fields


@pytest.mark.parametrize("code_", ["revert", "busy"])
def test_a_revert_failed_inside_the_run_is_told_by_the_result_alone(make, code_):
    """Откат в ходе: о неудаче говорит итог хода; повтор того же ответа после итога — тоже без отдельного слова.
    «Занят» — такой же итог: свободы своей службы хоста шлюз ждал сам. Причина — в записи шлюза."""
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    s1, c1 = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, s1, c1, "done", version=NEWER)
    u.st.tick(JOB)
    s2, c2 = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, s2, c2, "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    (_s, rev), = u.p.fleet.words("upd_revert")
    upd_ack(u.st, s1, rev, "revert_failed", version=NEWER, why={"c": code_})
    u.st.tick(JOB)
    run, err = u.api.run(), u.api.gateway(s1).step.error
    assert run.state == "rollback_failed" and run.revert_failed == [s1]
    assert (err.why, err.code) == ("gateway", code_), "причина оставшегося шлюза не записана"
    told = [e.variant for e in u.st.events.of(ev.evt_softwareUpdate_fleet_progress)]
    assert told.count("rollback_failed") == 1
    assert _told(u) == [], "неудача отката в ходе сказана отдельным словом сверх итога"
    upd_ack(u.st, s1, rev, "revert_failed", version=NEWER, why={"c": code_})
    assert _told(u) == [], "повтор ответа после итога сказан словом"


def test_an_answer_to_the_revert_of_a_run_changed_by_another_is_silent(make):
    u, store = _after_run(make, minutes=1, run_id="r2")
    _answer(u, "revert_failed", {"c": "revert"})
    assert _told(u) == [], "«не вернулся» о ходе, сменившемся другим"
    st = store.gw(1)
    assert (st["state"], st["hold"]) == ("", False), "неудача отката сменившегося хода осталась в записи"


def test_a_gateway_left_newer_by_a_replaced_run_is_led_down_and_told_if_it_stays(make):
    """Откат из удержания сменившегося хода не удался — шлюз не остаётся молча новее сервера: возврат вслед за ним
    новым номером; не вернулся и так — слово с кнопкой, один раз."""
    u, _store = _after_run(make, minutes=1, run_id="r2")
    _answer(u, "revert_failed", {"c": "revert"})
    u.st.tick(JOB)
    [(slot, body)] = u.p.fleet.words("upd_revert")
    assert slot == 1 and body["id"] != "c1" and body["to"] == "v" + VERSION
    for _ in range(2):
        upd_ack(u.st, 1, body, "revert_failed", version=NEWER, why={"c": "revert"})
        u.st.tick(JOB)
    assert [e.variant for e in _told(u)] == ["back"], "шлюз новее сервера, а слово не одно"


def test_an_answer_reverted_after_the_run_is_silent(make):
    u, store = _after_run(make, minutes=1)
    _answer(u, "reverted")
    assert _told(u) == []
    assert store.gw(1)["state"] == "reverted" and store.gw(1)["hold"] is False


def test_a_gateway_lost_mid_revert_and_back_with_a_failure_is_told_alone(make):
    """Шлюз 1 пропал посреди своего отката, ход кончился «откат не удался» из-за шлюза 2; шлюз 1 вернулся с ответом
    «откат не удался» — слово о нём одном (итог хода его не называл)."""
    u = _fleet(make, Gw(1), Gw(2), Gw(3))
    assert u.api.fleet_start("v" + NEWER)
    done = []
    for _ in range(2):
        u.st.tick(JOB)
        s, cmd = u.p.fleet.words("upd")[-1]
        upd_ack(u.st, s, cmd, "done", version=NEWER)
        u.p.fleet.gws[s].version = NEWER
        done.append(s)
    u.st.tick(JOB)
    s3, c3 = u.p.fleet.words("upd")[-1]
    assert s3 not in done
    upd_ack(u.st, s3, c3, "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    (last, rev_last), = u.p.fleet.words("upd_revert")
    assert last == done[1], "откат начался не с последнего шага"
    upd_ack(u.st, last, rev_last, "revert_failed", version=NEWER, why={"c": "revert"})
    u.st.tick(JOB)
    first, rev_first = u.p.fleet.words("upd_revert")[-1]
    assert first == done[0]
    u.p.fleet.gws[first].online = False                   # пропал посреди своего отката
    u.st.tick(JOB)
    u.st.clock.shift(minutes=16)
    u.st.tick(JOB)
    run = u.api.run()
    assert run.state == "rollback_failed" and run.revert_failed == [last]
    assert _told(u) == []
    u.p.fleet.gws[first].online = True
    rider(u.st).opened(first, NEWER)
    upd_ack(u.st, first, rev_first, "revert_failed", version=NEWER, why={"c": "revert"})
    told = _told(u)
    assert [e.fields["slot"]["id"] for e in told] == [first], "вернувшийся с неудачей шлюз не назван"


def test_the_service_journal_has_one_line_on_the_transition(make, caplog):
    u, _store = _after_run(make)
    caplog.set_level(logging.WARNING, logger="awgbot.agent.updates")
    u.st.tick(JOB)
    _answer(u, "revert_failed", {"c": "revert"})
    lines = [r for r in caplog.records if r.levelno == logging.WARNING and r.module == "outcome"]
    assert len(lines) == 1, f"строк журнала о шлюзе, не вернувшемся после хода: {len(lines)}"


# ── «🔁 Повторить» под словом ────────────────────────────────────────────────

def test_the_word_carries_the_start_of_the_fleet_and_is_heard():
    rec = catalog()[KIND].resolved("")
    assert rec.actions == ("do:fleet_start",)
    assert rec.urgency == "normal"


def _disp(u) -> Dispatcher:
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"bot"}), actor_rules=ACTORS, idem=MemoryIdem())
    disp.add("updates", updates_api.Api, u.api, only=frozenset({"fleet_start"}))
    return disp


def _press(disp: Dispatcher, tag: str, key: str):
    """Нажатие кнопки: поле `version` выпущенного слова как есть — параметром `updates.fleet_start`."""
    got, _fds = InProc(disp, client="bot", part="bot", via="agent").call("updates.fleet_start", {"tag": tag},
                                                                        actor="telegram:1", idem=key)
    return got


def _word_after(make, last: str):
    """Слово сказано; последний ход к моменту нажатия — в состоянии `last` (итог «откат не удался» придерживает
    команды вне хода, поэтому состояние ставится после слова)."""
    u, store = _after_run(make)
    u.st.tick(JOB)
    [word] = _told(u)
    store.put_dict(RUN, {**store.get_dict(RUN), "state": last})
    return u, word.fields["version"]


@pytest.mark.parametrize("last", ["rolled_back", "rollback_failed"])
def test_retry_under_the_word_starts_a_run_to_its_release_once_per_press(make, last):
    u, tag = _word_after(make, last)
    disp = _disp(u)
    first = _press(disp, tag, "bot-DUMMY.1")
    assert first and first != "r1", "«🔁 Повторить» не завёл ход с новым номером"
    run = u.api.run()
    assert run.state == "running" and run.id == first and run.tag == "v" + NEWER
    assert _press(disp, tag, "bot-DUMMY.1") == first, "повтор того же нажатия завёл второй ход"
    started = [e for e in u.st.events.of("evt_softwareUpdate_fleet_progress") if e.variant == "started"]
    assert len(started) == 1


@pytest.mark.parametrize("last", ["rolled_back", "rollback_failed"])
def test_retry_under_the_word_is_refused_when_the_target_changed(make, last):
    u, tag = _word_after(make, last)
    u.p.gh.add(NEWEST)
    u.api.check()
    with pytest.raises(ApiError) as e:
        _press(_disp(u), tag, "bot-DUMMY.2")
    assert code(e.value) == ("failed", CHANGED)
    assert u.api.run().state == last and u.api.run().id == "r1", "отказ тронул ход"


def test_retry_under_an_old_word_after_another_run_to_a_newer_release_is_refused(make):
    """Слово о ходе r1; после него ход r2 к более новому выпуску откатился — кнопка старого слова его не заводит."""
    u, tag = _word_after(make, "rolled_back")
    u.p.gh.add(NEWEST)
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(RUN, {**store.get_dict(RUN), "id": "r2", "tag": "v" + NEWEST})
    with pytest.raises(ApiError) as e:
        _press(_disp(u), tag, "bot-DUMMY.3")
    assert code(e.value) == ("failed", CHANGED)
    assert u.api.run().id == "r2" and u.api.run().state == "rolled_back"


# ── запоздалый ответ вперёд после суждения об откате ────────────────────────

def _judged(make, how: str):
    """Откат после хода рассужен: по сроку или ответом «откат не удался»."""
    if how == "term":
        u, store = _after_run(make)
        u.st.tick(JOB)
    else:
        u, store = _after_run(make, minutes=1)
        _answer(u, "revert_failed", {"c": "revert"})
    assert len(_told(u)) == 1
    return u, store


def _journal(caplog) -> int:
    return len([r for r in caplog.records if r.levelno == logging.WARNING and r.module == "outcome"])


@pytest.mark.parametrize("late", ["accepted", "done", "failed"])
@pytest.mark.parametrize("how", ["term", "answer"])
def test_a_late_forward_answer_after_the_verdict_leaves_the_record_and_the_word(make, caplog, how, late):
    caplog.set_level(logging.WARNING, logger="awgbot.agent.updates")
    u, store = _judged(make, how)
    before = dict(store.gw(1))
    _answer(u, late, FAIL if late == "failed" else None)
    assert store.gw(1) == before, "запоздалый ответ вперёд переписал рассуженную запись"
    _answer(u, "revert_failed", {"c": "revert"})
    assert len(_told(u)) == 1, "повтор ответа после запоздалого — второе слово"
    assert _journal(caplog) == 1, "повтор ответа после запоздалого — вторая строка журнала"


def test_a_late_done_after_reverted_keeps_reverted(make):
    u, store = _after_run(make, minutes=1)
    _answer(u, "reverted")
    _answer(u, "done")
    assert store.gw(1)["state"] == "reverted"


def test_a_late_done_after_a_failed_revert_inside_the_run_brings_no_word(make):
    u = _fleet(make, Gw(1), Gw(2))
    assert u.api.fleet_start("v" + NEWER)
    u.st.tick(JOB)
    s1, c1 = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, s1, c1, "done", version=NEWER)
    u.st.tick(JOB)
    s2, c2 = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, s2, c2, "failed", version=VERSION, why=FAIL)
    u.st.tick(JOB)
    (_s, rev), = u.p.fleet.words("upd_revert")
    upd_ack(u.st, s1, rev, "revert_failed", version=NEWER, why={"c": "revert"})
    u.st.tick(JOB)
    assert u.api.run().state == "rollback_failed"
    upd_ack(u.st, s1, c1, "done", version=NEWER)          # запоздалый ответ вперёд той же команды
    upd_ack(u.st, s1, rev, "revert_failed", version=NEWER, why={"c": "revert"})
    assert _told(u) == [], "шлюз, уже названный итогом хода, назван отдельным словом"


def test_the_term_then_reverted_takes_the_answer_without_a_second_word(make):
    u, store = _judged(make, "term")
    _answer(u, "reverted")
    assert store.gw(1)["state"] == "reverted", "ответ отката после суждения по сроку не записан"
    assert len(_told(u)) == 1


def test_the_term_then_an_answer_without_a_reason_is_the_gateway_without_a_code(make):
    u, store = _judged(make, "term")
    _answer(u, "revert_failed")
    err = store.gw(1)["error"]
    assert err and err["why"] == "gateway" and not err.get("code"), "ответ без причины стёр причину в записи"
    assert len(_told(u)) == 1
