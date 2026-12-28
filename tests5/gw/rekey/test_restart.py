"""Перезапуск агента посреди смены ключей: сборка заново над той же базой доводит переход или возвращает прежние.

Цена ошибки: запись `switched` после применения — агент, упавший посреди постановки, не знает, что линк уже на
новых ключах, и не вернётся сам; переход, забытый перезапуском, — шлюз сутки на мёртвых ключах; принятые ключи
пропадают при рестарте, и `link_go` сервера получает отказ.
"""
from __future__ import annotations

from awgbot.agent.gw.rekey import model as rekey_model

from ._make import (FAILED, K_NEW, K_OLD, NAME, RID, SERVER, Crash, invited, next_word, restart,
                    server_word, switched)


def _switched_at(w) -> object:
    """Момент, от которого считается срок ответа сервера, — из записи перехода (договором не показывается)."""
    from awgbot.agent.gw.rekey.store import Store
    return Store(w.st.kernel, clock=w.st.clock.clock).rec().get("switched_at")


def test_switched_is_written_before_the_link_is_applied(w):
    """Процесс упал посреди постановки нового конфига: после перезапуска переход — `switched`, а не «готов»."""
    invited(w.p)
    w.scene.outcomes = [Crash()]
    try:
        w.p.word("link_go", server_word("link_go", {"id": RID}))
    except Crash:
        pass
    p2 = restart(w.st, w.scene)
    rk = p2.api.state()
    assert rk is not None and rk.phase == "switched", "состояние записано после применения"
    assert p2.api.busy() is True


def test_after_a_restart_in_the_switch_the_term_brings_the_old_keys_back_once(w):
    switched(w.st, w.p)
    since = _switched_at(w)
    p2 = restart(w.st, w.scene)
    p2.start()
    assert _switched_at(w) == since, "отсчёт переключения начат заново после перезапуска"
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    p2.tick()
    p2.tick()
    assert w.scene.switched_keys()[-1].priv == K_OLD, "прежний конфиг не вернулся после перезапуска"
    assert [e.kind for e in w.st.events.emitted] == [FAILED]


def test_after_a_restart_in_the_switch_the_server_word_fixes_the_new_keys(w):
    switched(w.st, w.p)
    p2 = restart(w.st, w.scene)
    p2.start()
    p2.part.opened(SERVER)
    assert w.scene.said("link_done") == [{"id": RID, "ok": True, "keys": "new"}]
    assert w.scene.switched_keys()[-1].priv == K_NEW


def test_a_restart_before_link_go_keeps_the_taken_keys(w):
    w.p.word("link_next", next_word())
    p2 = restart(w.st, w.scene)
    p2.start()
    assert p2.api.state().phase == "ready", "принятые ключи пропали при перезапуске"
    p2.word("link_next", next_word())
    assert w.scene.acks()[-1] == (RID, "ready", "")


def test_a_refusal_survives_a_restart(w):
    invited(w.p)
    w.scene.outcomes = ["failed"]
    w.p.word("link_go", server_word("link_go", {"id": RID}))
    p2 = restart(w.st, w.scene)
    p2.word("link_next", next_word())
    assert w.scene.acks()[-1][:2] == (RID, "declined") and len(w.scene.switches) == 1


def test_the_module_declares_its_start_step_and_its_tick(w):
    starts = [s.name for s in w.st.built.starts]
    assert starts and all(n.startswith(NAME + ".") for n in starts), f"шаги старта: {starts}"
    jobs = {j.name: j for j in w.st.built.jobs}
    assert "gw.rekey.step" in jobs
    when = jobs["gw.rekey.step"].when
    assert getattr(when, "seconds", None) == rekey_model.GUARD_S, f"страховочный ход не раз в {rekey_model.GUARD_S} с: {when}"
