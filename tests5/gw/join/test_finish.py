"""Конец сопряжения: полная обвязка после закреплённой смены ключей (такт `gw.join.finish`), первый документ на
постоянных ключах, `join_done` и ответ сервера; шлюз без бота доходит до конца так же.

Цена ошибки: полная обвязка встаёт на ключах токена — карантин снят, а слот у сервера ещё не закреплён; «ещё
применяется» от службы хоста запускает второе задание поверх идущего; сопряжение без бота не кончается никогда —
через сутки заявка «зависла»; `join_done` уходит дважды или не уходит.
"""
from __future__ import annotations

from awgbot.agent.gw.host.model import INSTALL_WAIT_S
from awgbot.agent.gw.rekey.model import Rekey

from ._make import CHANNEL_PORT, FINISH, JID, SERVER, accepted, linked, server_word


def _rekey(w, phase):
    w.scene.rk_state = Rekey(phase=phase, key_print="ab12 cd34", auto="join", since=w.st.clock.moment())
    w.scene.rk_busy = phase in ("switched", "back")


def test_the_finish_tick_is_woken_by_the_change_of_keys(w):
    jobs = {j.name: j for j in w.st.built.jobs}
    assert FINISH in jobs and "gw.rekey" in jobs[FINISH].wake


def test_the_full_plumbing_waits_for_the_fixed_change_of_keys(w):
    accepted(w.st, w.scene, w.p)
    for phase in ("ready", "switched"):
        _rekey(w, phase)
        w.st.commit_of("gw.rekey")
        w.st.sched.run_woken()
        assert w.scene.installs == [], f"полная обвязка встала при переходе в {phase}"
    w.scene.rk_state, w.scene.rk_busy = None, False
    w.st.commit_of("gw.rekey")
    assert FINISH in w.st.sched.run_woken()
    assert [port for port, _ in w.scene.installs] == [CHANNEL_PORT]
    assert w.p.api.phase() == "linked"


def test_no_plumbing_before_the_code(w):
    from ._make import paired
    paired(w.st, w.scene, w.p)
    w.st.commit_of("gw.rekey")
    w.st.sched.run_woken()
    w.p.finish()
    assert w.scene.installs == [] and w.p.api.phase() == "pairing"


def test_still_applying_is_not_repeated_before_the_job_ends(w):
    accepted(w.st, w.scene, w.p)
    w.scene.install_outcomes = ["retry"]
    w.p.finish()
    assert len(w.scene.installs) == 1 and w.p.api.phase() == "accepted"
    w.st.clock.shift(seconds=60)
    w.p.finish()
    assert len(w.scene.installs) == 1, "второе задание обвязки поверх идущего"
    w.st.clock.shift(seconds=INSTALL_WAIT_S)
    w.p.finish()
    assert len(w.scene.installs) == 2 and w.p.api.phase() == "linked"


def test_a_busy_plumbing_is_retried_later_not_at_once(w):
    accepted(w.st, w.scene, w.p)
    w.scene.install_outcomes = ["busy"]
    w.p.finish()
    w.p.finish()
    assert len(w.scene.installs) == 1 and w.p.api.phase() == "accepted"
    w.st.clock.shift(seconds=INSTALL_WAIT_S + 60)
    w.p.finish()
    assert w.p.api.phase() == "linked"


def test_a_failed_plumbing_is_told_as_plumbing(w):
    accepted(w.st, w.scene, w.p)
    w.scene.install_outcomes = ["failed"]
    w.p.finish()
    assert w.p.api.progress().why == "plumbing" and w.p.api.phase() != "linked"


def test_a_gateway_without_a_bot_ends_the_pairing_with_the_first_document(w):
    """Первый документ на постоянных ключах — конец сопряжения; бот для этого не нужен."""
    linked(w.st, w.scene, w.p)
    assert w.p.api.doc_applied() is True
    assert w.scene.said("join_done") == [{"id": JID}], "итог сопряжения серверу не ушёл"
    assert w.p.api.doc_applied() is False, "второй документ — снова конец сопряжения"
    assert len(w.scene.said("join_done")) == 1


def test_join_done_ok_closes_the_pairing(w):
    linked(w.st, w.scene, w.p)
    w.p.api.doc_applied()
    w.p.word("join_done_ok", server_word("join_done_ok", {"id": JID}))
    assert w.p.api.phase() == "done" and w.p.api.progress().phase == "done"
    assert "join" not in w.p.part.hello()


def test_a_pairing_by_command_is_never_announced_as_installed(w):
    """Итог подключения командой серверу — `join_done`; второго «установлен» нет."""
    w.p.start()
    linked(w.st, w.scene, w.p)
    w.p.api.doc_applied()
    w.p.word("join_done_ok", server_word("join_done_ok", {"id": JID}))
    w.p.part.opened(SERVER)
    w.p.part.opened(SERVER)
    assert w.scene.said("installed") == []
