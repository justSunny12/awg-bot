"""Переключение ключей линка, когда исход постановки неизвестен (`gw.host.link_switch` → `retry{unknown}`).

Цена ошибки: «не узнать» принято за «скрипт отказал и вернул прежний» — оба конфига перехода стёрты, серверу ушёл
отказ, а служба хоста тем временем дописала новый конфиг: шлюз на новых ключах, сервер на прежних, линк мёртв и
возвращаться не на что.
"""
from __future__ import annotations

from awgbot.agent.gw.host.model import Applied
from awgbot.agent.gw.rekey import model as rekey_model

from ._make import FAILED, K_NEW, K_OLD, RID, asked_and_ready, keys_of, server_word, switched

UNKNOWN = Applied(state="retry", changed=(), how=None, why="unknown", detail="DUMMY timeout")


def _events(w):
    return [e.kind for e in w.st.events.emitted]


def test_an_unknown_outcome_of_the_switch_keeps_the_transition_and_repeats_the_step(w):
    asked_and_ready(w.p)
    w.scene.outcomes = [UNKNOWN]
    w.p.word("link_go", server_word("link_go", {"id": RID}))
    assert w.p.api.state().phase == "switched", "переход сорван неизвестным исходом"
    assert [a for a in w.scene.acks() if a[1] == "declined"] == [] and FAILED not in _events(w)
    for _ in range(3):
        if len(w.scene.switches) >= 2:
            break
        w.st.clock.shift(seconds=rekey_model.TICK_S)
        w.p.tick()
    assert len(w.scene.switches) >= 2, "шаг переключения не повторён после неизвестного исхода"
    assert {k.priv for k in w.scene.switched_keys()} == {K_NEW}
    assert keys_of(w.scene.live).priv == K_NEW


def test_an_unknown_outcome_on_the_way_back_repeats_the_way_back(w):
    switched(w.st, w.p)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.scene.outcomes = [UNKNOWN]
    for _ in range(4):
        w.p.tick()
        w.st.clock.shift(seconds=rekey_model.TICK_S)
    assert w.scene.switched_keys()[-1].priv == K_OLD, "возврат брошен после неизвестного исхода"
    assert keys_of(w.scene.live).priv == K_OLD
