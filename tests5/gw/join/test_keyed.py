"""Фаза `keyed` — постоянные ключи закреплены, обвязки ещё нет: факт фиксации без часов, полная обвязка тактом до
удачи, перезапуск в `keyed`, побудки ядра.

Цена ошибки: шаг часов назад или выключение на сутки между кодом и фиксацией — шлюз на постоянных ключах навсегда
без обвязки (документ сервера отвергается, сопряжение висит); не вставшая обвязка объявлена `linked` — документ сервера
пишет в юнит, которого нет, и сервер больше не повторяет; перезапуск агента в `keyed` — обвязку никто не ставит до
новой команды; коммит фазы `linked` не будит снимок — документ, отвергнутый до обвязки, приходит лишь тактом сверки.
"""
from __future__ import annotations

from datetime import timedelta

from awgbot.agent.gw.join import model as join_model
from awgbot.agent.gw.mon.jobs import PUSH_WAKE
from awgbot.agent.gw.mon.model import PUSH_JOB
from awgbot.agent.kernel.db import DATA, Commit
from awgbot.agent.kernel.sched import Job, OnDemand
from tests5.kit.sched import ManualSched
from tests5.kit.stand import _order

from ._make import FINISH, JID, JID2, ServerSide, accepted, fix, fixed, paired, restart, token


def _commits(w) -> list[frozenset[str]]:
    got: list[frozenset[str]] = []
    w.st.kernel.on_commit(lambda c: got.append(c.owners))
    return got


# ── фиксация без часов ──────────────────────────────────────────────────────
def test_a_clock_stepped_back_between_the_code_and_the_fixing_still_gives_keyed(w):
    accepted(w.st, w.scene, w.p)
    w.st.clock._now = w.st.clock._now - timedelta(hours=2)          # перевод часов назад на хосте
    fix(w.st, w.p)
    assert w.p.api.phase() == "keyed"
    w.st.sched.run_woken()
    assert w.p.api.phase() == "linked" and len(w.scene.installs) == 1


def test_fixing_outside_accepted_changes_nothing(w):
    """Фиксация чужого перехода (новая команда уже идёт) фазу этого сопряжения не двигает."""
    paired(w.st, w.scene, w.p)
    fix(w.st, w.p)
    assert w.p.api.phase() == "pairing"
    assert dict(w.p.part.hello()).get("join") == JID, "поля сопряжения пропали из приветствия"


def test_the_hello_in_keyed_carries_no_pairing_fields(w):
    fixed(w.st, w.scene, w.p)
    assert dict(w.p.part.hello()) == {}
    assert w.p.part.port() is not None, "порт канала из токена пропал до полной обвязки"
    assert w.p.api.fresh_uplink() is True


def test_a_restart_in_keyed_without_a_change_of_keys_record_asks_for_the_plumbing(w):
    """Записи перехода у `gw.rekey` уже нет (фиксация её сняла), коммита, который разбудил бы такт, больше не будет:
    шаг старта просит такт сам, но обвязку не ставит (она минутами держала бы старт)."""
    fixed(w.st, w.scene, w.p)
    w.st.sched.woken()                                                # побудка фиксации — прежнему процессу
    w.st.sched._woken.clear()
    p2 = restart(w.st, w.scene)
    p2.start()
    assert w.scene.installs == [], "шаг старта сам ставит обвязку"
    assert FINISH in w.st.sched.woken(), "после перезапуска в keyed такт обвязки никто не просит"
    p2.finish()
    assert p2.api.phase() == "linked" and len(w.scene.installs) == 1


# ── обвязка до удачи ────────────────────────────────────────────────────────
def test_failed_plumbing_rounds_commit_nothing_and_the_reason_is_fresh_until_a_restart(w):
    """Причина отказа — память процесса: круг повтора ничего не пишет при любом хвосте вывода, ход несёт текст
    последнего круга; после перезапуска причина не известна до первого круга."""
    fixed(w.st, w.scene, w.p)
    w.scene.install_outcomes = ["failed", "failed", "failed", "ok"]
    commits = _commits(w)
    w.p.finish()
    got = w.p.api.progress()
    assert (got.phase, got.why, got.detail) == ("keyed", "plumbing", "DUMMY plumbing"), got
    w.p.finish()
    w.st.clock.shift(seconds=join_model.INSTALL_RETRY_S - 5)
    w.p.finish()
    assert len(w.scene.installs) == 1, "служба хоста спрошена снова раньше срока"
    w.scene.install_detail = "DUMMY other tail"
    w.st.clock.shift(seconds=10)
    w.p.finish()
    assert len(w.scene.installs) == 2 and w.p.api.phase() == "keyed"
    assert w.p.api.progress().detail == "DUMMY other tail", "в ходе — причина прошлого круга"
    assert commits == [], "круг отказа обвязки пишет в базу"
    p2 = restart(w.st, w.scene)
    got = p2.api.progress()
    assert (got.phase, got.why, got.detail) == ("keyed", "", ""), "причина пережила перезапуск без нового круга"
    p2.finish()
    assert len(w.scene.installs) == 3 and p2.api.progress().why == "plumbing"
    assert commits == []
    w.st.clock.shift(seconds=join_model.INSTALL_RETRY_S + 1)
    p2.finish()
    got = p2.api.progress()
    assert (got.phase, got.why, got.detail) == ("linked", "", ""), "причина пережила вставшую обвязку"


def test_a_clock_stepped_back_after_a_refusal_does_not_stretch_the_pause(w):
    """Пауза повтора — секунды эпохи: шаг часов назад на сутки не превращает минуту в сутки."""
    fixed(w.st, w.scene, w.p)
    w.scene.install_outcomes = ["failed", "ok"]
    w.p.finish()
    w.st.clock._now = w.st.clock._now - timedelta(days=1)
    w.p.finish()
    assert len(w.scene.installs) == 2 and w.p.api.phase() == "linked"



def test_a_plumbing_refusal_after_a_new_command_leaves_the_new_pairing_alone(w):
    """Пока обвязка ставилась, пришла новая команда: отказ чужой обвязки не даёт новому сопряжению ни причины, ни
    срока повтора — его `keyed` ставит обвязку сразу."""
    fixed(w.st, w.scene, w.p)
    w.scene.install_outcomes = ["failed"]
    put = w.scene._install

    def install_while_a_new_command_comes(channel_port, env):
        got = put(channel_port, env)
        w.p.api.begin(token(w.st.clock, join_id=JID2))
        return got
    w.scene.gwhost.reset("install").answer_with("install", install_while_a_new_command_comes)
    assert w.p.finish() is None, "такт чужой обвязки назначил себе повтор"
    got = w.p.api.progress()
    assert (got.phase, got.id, got.why, got.detail) == ("pairing", JID2, "", ""), got
    assert w.p.api._ctx.live.install_after == 0, "срок повтора чужой обвязки достался новому сопряжению"
    srv = ServerSide(w.p.part.hello(), join_id=JID2)
    w.p.word("join_eph", srv.eph_word(w.st.clock))
    w.p.word("join_ok", srv.ok_word())
    assert w.p.side.open(srv.link_box()) is not None
    fix(w.st, w.p)
    assert w.p.api.phase() == "keyed"
    w.p.finish()
    assert len(w.scene.installs) == 2 and w.p.api.phase() == "linked", "обвязка нового сопряжения ждёт чужой срок"


# ── побудки ядра ────────────────────────────────────────────────────────────
def test_the_fixing_commit_of_both_owners_wakes_the_finish_tick(w):
    accepted(w.st, w.scene, w.p)
    commits = _commits(w)
    fix(w.st, w.p)
    assert commits == [frozenset({"gw.rekey", "gw.join"})]
    assert FINISH in w.st.sched.woken()


def test_the_linked_commit_of_the_pairing_wakes_the_snapshot(w):
    """Документ, отвергнутый до обвязки, возвращает снимок: коммит фазы `linked` будит `gw.mon.push`."""
    fixed(w.st, w.scene, w.p)
    commits: list[Commit] = []
    w.st.kernel.on_commit(commits.append)
    w.st.sched.run_woken()
    assert w.p.api.phase() == "linked" and [c.owners for c in commits] == [frozenset({"gw.join"})]
    assert commits[0].kind == DATA, "коммит фазы linked отмечен счётчиками — снимок он не разбудит"
    mon = ManualSched("gw.mon", role="gateway", order=_order("gateway"))
    mon.add_all([Job(PUSH_JOB, OnDemand(), lambda: None, wake=PUSH_WAKE)])
    mon.committed(commits[0])
    assert mon.woken() == (PUSH_JOB,)
