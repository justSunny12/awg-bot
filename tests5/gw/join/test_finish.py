"""Конец сопряжения: полная обвязка после закреплённой смены ключей (такт `gw.join.finish`), первый документ на
постоянных ключах, `join_done` и ответ сервера; шлюз без бота доходит до конца так же.

Цена ошибки: полная обвязка встаёт на ключах токена — карантин снят, а слот у сервера ещё не закреплён; «ещё
применяется» от службы хоста запускает второе задание поверх идущего; сопряжение без бота не кончается никогда —
через сутки заявка «зависла»; `join_done` уходит дважды или не уходит.
"""
from __future__ import annotations

from awgbot.agent.gw.host.model import INSTALL_WAIT_S
from awgbot.agent.gw.join import model as join_model
from awgbot.agent.gw.rekey.model import Rekey

from ._make import (CHANNEL_PORT, FINISH, GW_ADDR, GW_PRIV, JID, SERVER, VPS_PUB, accepted, b64, fixed, linked,
                    server_word)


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
    _rekey(w, "fixed")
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


def test_still_applying_is_not_repeated_before_the_retry_term(w):
    fixed(w.st, w.scene, w.p)
    w.scene.install_outcomes = ["retry"]
    w.p.finish()
    assert len(w.scene.installs) == 1 and w.p.api.phase() == "accepted"
    w.p.finish()
    w.st.clock.shift(seconds=join_model.INSTALL_RETRY_S - 5)
    w.p.finish()
    assert len(w.scene.installs) == 1, "задание обвязки спрошено снова раньше срока"
    w.st.clock.shift(seconds=10)
    w.p.finish()
    assert len(w.scene.installs) == 2 and w.p.api.phase() == "linked"


def test_a_busy_plumbing_is_retried_later_not_at_once(w):
    fixed(w.st, w.scene, w.p)
    w.scene.install_outcomes = ["busy"]
    w.p.finish()
    w.p.finish()
    assert len(w.scene.installs) == 1 and w.p.api.phase() == "accepted"
    w.st.clock.shift(seconds=INSTALL_WAIT_S + 60)
    w.p.finish()
    assert w.p.api.phase() == "linked"


def test_a_failed_plumbing_is_told_as_plumbing(w):
    fixed(w.st, w.scene, w.p)
    w.scene.install_outcomes = ["failed"]
    w.p.finish()
    got = w.p.api.progress()
    assert got.why == "plumbing" and got.detail, "причина неудачи обвязки не видна терминалу"
    assert w.p.api.phase() == "linked", "сопряжение застряло: обвязку перевыставит документ сервера (как в 4.2.0)"
    w.st.clock.shift(seconds=600)
    w.p.finish()
    assert len(w.scene.installs) == 1, "неудачную обвязку повторяет сопряжение, а не документ"


def test_no_plumbing_while_the_change_of_keys_is_not_begun(w):
    """«Не начата» (`None`) — не «закреплена»: код подтверждён, а постоянные ключи ещё не пришли."""
    accepted(w.st, w.scene, w.p)
    w.scene.rk_state = None
    w.st.commit_of("gw.rekey")
    w.st.sched.run_woken()
    w.p.finish()
    assert w.scene.installs == [] and w.p.api.phase() == "accepted"


def test_a_fixed_change_of_a_previous_pairing_does_not_count(w):
    """Запись `fixed` прошлого подключения живёт сутки: новая команда с подтверждённым кодом её не берёт."""
    stale = w.st.clock.moment()
    w.st.clock.shift(seconds=600)
    accepted(w.st, w.scene, w.p)
    w.scene.rk_state = Rekey(phase="fixed", key_print="ab12 cd34", auto="join", since=stale)
    w.p.finish()
    assert w.scene.installs == [] and w.p.api.phase() == "accepted"
    assert "join" in w.p.part.hello(), "чужая фиксация сняла поля сопряжения из приветствия"


def test_a_fixed_change_of_keys_takes_the_pairing_fields_out_of_the_hello(w):
    """Сервер уже на постоянных ключах: приветствие с номером заявки во время полной обвязки он счёл бы чужим."""
    fixed(w.st, w.scene, w.p)
    assert "join" not in w.p.part.hello()


def test_the_link_still_on_the_token_keys_gets_no_plumbing(w):
    fixed(w.st, w.scene, w.p)
    w.scene.live = (f"[Interface]\nPrivateKey = {b64(GW_PRIV)}\nAddress = {GW_ADDR}/30\n\n"
                    f"[Peer]\nPublicKey = {b64(VPS_PUB)}\nAllowedIPs = 10.99.0.4/30\n")
    w.p.finish()
    assert w.scene.installs == [] and w.p.api.phase() == "accepted"


def test_the_first_document_sets_the_first_start_if_missing_and_counts_installed_as_said(w):
    """Конец сопряжения — отметка первого запуска (как в 4.2.0); «установлен» не уходит: итог сказал `join_done`."""
    w.scene.fresh = False
    w.p.start()
    assert w.p.api.first_start() is None
    linked(w.st, w.scene, w.p)
    w.p.api.doc_applied()
    assert w.p.api.first_start() == w.st.clock.moment()
    w.p.word("join_done_ok", server_word("join_done_ok", {"id": JID}))
    w.p.part.opened(SERVER)
    assert w.scene.said("installed") == []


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


def test_join_done_goes_until_the_server_accepts_it_and_not_after(w):
    """Не ушло сразу — уходит в начале следующих сессий; после `join_done_ok` — больше нет, а ход «готово» терминал
    видит до следующей команды (иначе опрос хода увидел бы «подключения нет» вместо «готово»)."""
    linked(w.st, w.scene, w.p)
    w.scene.online = False
    w.p.api.doc_applied()
    w.scene.online = True
    w.p.part.opened(SERVER)
    assert len(w.scene.said("join_done")) == 2
    w.p.word("join_done_ok", server_word("join_done_ok", {"id": JID}))
    w.p.part.opened(SERVER)
    assert len(w.scene.said("join_done")) == 2, "принятый сервером конец сопряжения повторяется"
    assert w.p.api.progress().phase == "done"
