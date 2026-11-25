"""Сверка с автоматом `quorum_lead`: ключ, записанный исполнителем по просьбе правила, автомат считает годным."""
from __future__ import annotations

import itertools

from awgbot.agent.kernel.state import State
from awgbot.agent.quorum.model import threshold
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X, Gens, Share, Shares
from awgbot.agent.reserve.quorum.model import QKeysDrop, QKeysSync
from awgbot.agent.reserve.quorum.qk_build import build_qk
from tests5.reserve.qkeys._make import EngineStub
from tests5.reserve.qlead._make import M_GEN, make


def _side(rig):
    """Сторона ключей над базой и подставными соседями стенда лидера."""
    n = itertools.count(1)

    def shares(xs, t):
        return Shares(t=t, points=tuple(Share(x=x, y=f"{x:02x}" * 16) for x in xs), box="cd" * 56,
                      qf=f"{next(n):016x}", gen=rig.keys.info().m)
    rig.keys.answer_with("shares", shares)
    rig.slots.answer("channel_touch", None)
    rig.session.answer("say", True)
    state = State(rig.kernel, "st_reserve", owner="reserve", strict=True, clock=rig.clock.clock)
    return build_qk(EngineStub(), rig.kernel, state, rig.keys, rig.session, rig.store, rig.slots, rig.clock.clock,
                    rig.clock.monotonic)


def _asked(rig, side, key):
    """Действие, какое правило автомата просит для нынешних слотов; после него автомат читает ключ у стороны."""
    if rig.ids:
        op = QKeysSync(t=threshold(1 + len(rig.ids)), xs=(RESERVE_X, *(n + GATEWAY_X0 for n in rig.ids)))
    else:
        op = QKeysDrop()
    done = side.execute(op, key).body
    assert done.ok
    rig.qk = side.info()
    return done


def test_the_key_written_for_the_rule_fits_the_facts(tmp_path):
    """Цена ошибки: автомат просит многочлен каждым тактом — запись исполнителя ему не подходит."""
    rig = make(tmp_path)
    side = _side(rig)
    assert not rig.facts().qkeys_fit
    _asked(rig, side, "k1")
    assert rig.facts().qkeys_fit and rig.qk.m_gen == M_GEN and rig.slots.calls_of("channel_touch") == [
        {"slot": 1}, {"slot": 2}]


def test_added_slot_unfits_until_the_next_sync(tmp_path):
    rig = make(tmp_path)
    side = _side(rig)
    _asked(rig, side, "k1")
    rig.gateways(1, 2, 3)
    assert not rig.facts().qkeys_fit
    done = _asked(rig, side, "k2")
    assert rig.facts().qkeys_fit and (done.q_gen, done.first) == (2, False)


def test_no_gateways_unfits_until_the_drop(tmp_path):
    rig = make(tmp_path)
    side = _side(rig)
    _asked(rig, side, "k1")
    rig.gateways()
    assert not rig.facts().qkeys_fit
    _asked(rig, side, "k2")
    assert rig.qk is None and rig.facts().qkeys_fit


def test_new_generation_of_m_unfits(tmp_path):
    rig = make(tmp_path)
    side = _side(rig)
    _asked(rig, side, "k1")
    rig.keys.reset("info").answer("info", Gens(m=M_GEN + 1, k=2, mf="ef" * 8, code=1))
    assert not rig.facts().qkeys_fit
    _asked(rig, side, "k2")
    assert rig.facts().qkeys_fit and rig.qk.m_gen == M_GEN + 1
