"""Сторона лидера кворума: шаги такта доходят до своих правил, сбой шага не отменяет сроков машины лидера, побудка до
срока и проба без машины фактов зря не пересобирают."""
from __future__ import annotations

import logging

from awgbot.agent.reserve.quorum.lead_side import LOG_STEP
from awgbot.agent.reserve.quorum.model import QuoTick

from ._make import FENCED, LOGGER, PeerSt, T, make


def test_the_steps_of_keys_reach_their_rules(tmp_path):
    """Цена ошибки: шаг выпал из такта — ящик кода не восстанавливается, многочлен ключа кворума не просится."""
    rig = make(tmp_path)
    rig.keys.reset("code_box").answer("code_box", None)
    rig.side.tick()
    assert {"T01", "T05c", "T08"} <= set(rig.rules())


def test_the_steps_of_an_adopted_epoch_run_with_the_tick(tmp_path):
    """Цена ошибки: вторая сторона не узнаёт словом, что я следую за её эпохой, а отметки отъезда не ставятся."""
    rig = make(tmp_path).lead()
    rig.see("b", e=rig.jrn.epoch + 2)
    rig.side.tick()
    assert rig.rules().count("T34") == 1
    rig.put("out", state="away")
    rig.put("session", peer_st=PeerSt("serving"), peer_st_at=rig.clock.moment())
    rig.side.tick()
    assert "T40" in rig.rules() and rig.data().adopted.hosting_seen


def test_a_quorum_fence_of_the_journal_left_without_a_pair_is_lifted_by_the_tick(tmp_path):
    rig = make(tmp_path, paired=False)
    rig.put("jrn_meta", role="fenced", fence=("quorum",))
    rig.side.tick()
    assert rig.rules() == ["T51b"] and rig.roles == [("holder", "unfence_unpaired")]


def test_a_failed_step_does_not_cancel_the_leader_deadline(tmp_path, caplog):
    """Цена ошибки: отказ одного шага такта оставляет лидера без лишения кворума."""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    rig = make(tmp_path).lead()
    send = rig.engine.send

    def broken(key, event):
        if isinstance(event.body, QuoTick) and event.body.step == "wanted":
            raise RuntimeError("DUMMY")
        return send(key, event)

    rig.engine.send = broken
    rig.shift(T.yes_window_s + T.down_s)
    rig.side.tick()
    assert rig.state() == "fenced" and len(rig.told(FENCED)) == 1
    failed = [r for r in caplog.records if r.name == LOGGER and isinstance(r.args, tuple) and r.args[:1] == (LOG_STEP,)]
    assert len(failed) == 1


def test_an_early_wake_up_reads_nothing(tmp_path):
    """Побудку зовут часто: до срока она соседей не спрашивает и события автомату не шлёт."""
    rig = make(tmp_path).lead()
    asked = len(rig.slots.calls_of("list"))
    rig.shift(1)
    rig.side.due()
    rig.side.due()
    assert len(rig.slots.calls_of("list")) == asked


def test_probes_without_a_machine_rebuild_the_facts_once_a_second(tmp_path):
    """Цена ошибки: поток проб при выключенном кворуме собирает снимок фактов на каждую датаграмму."""
    rig = make(tmp_path)
    asked = len(rig.slots.calls_of("list"))
    for _ in range(5):
        assert rig.see("b") == [None]
    assert len(rig.slots.calls_of("list")) == asked + 1
    rig.shift(1)
    rig.see("b")
    assert len(rig.slots.calls_of("list")) == asked + 2
