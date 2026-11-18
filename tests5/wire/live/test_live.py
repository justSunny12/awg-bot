"""Живость постоянного линка (`wire/live/liveness.py`) и улики вместо зонда (`wire/live/evidence.py`).

Цена ошибки: ложное «недоступна» от одной потерянной keepalive — со звуком администратору и голосом за переезд;
проба без подозрения — прикладное слово в простое по ровному такту (маячок); «недоступна» без трёх проб —
секунды до ложного переезда; «снова на связи» дважды — шум; зонд наружу, когда путь уже доказан трафиком, —
сигнатура без пользы; строго периодический зонд в простое — метроном; ответы своего канала, принятые за
трафик пользователей, — мёртвый путь выглядит живым.
"""
from __future__ import annotations

import random

import pytest

from awgbot.agent.wire.live import evidence as evm, liveness as lvm

T0 = 10_000.0
SUSPECT, PROBE = 40, 15


def _step(lv, t, rx):
    return lvm.step(lv, t, rx, suspect_s=SUSPECT, probe_s=PROBE)


def _run(lv, until, rx_at, *, start, answer=None):
    out, t = [], start
    while t <= until:
        act = _step(lv, t, rx_at(t))
        if act:
            out.append((t, act))
            if answer:
                answer(t, act)
        t += 5
    return out


def _alive(lv=None):
    lv = lv or lvm.Liveness()
    assert _step(lv, T0, 100) == ""
    return lv


def test_constants():
    assert (lvm.PROBE_EVERY, lvm.PROBE_COUNT) == (5, 3)


def test_silence_shorter_than_suspect_is_nothing():
    lv = _alive()
    for t in (T0 + 5, T0 + 20, T0 + 35, T0 + 39):
        assert _step(lv, t, 100) == ""
    assert lv.state == "ok"


def test_suspect_then_three_probes_then_down_once():
    lv = _alive()
    acts = _run(lv, T0 + 120, lambda t: 100, start=T0 + 5)
    assert acts == [(T0 + 40, "ping"), (T0 + 45, "ping"), (T0 + 50, "ping"), (T0 + 55, "down")], acts
    assert lv.state == "down" and lv.t0 == T0 + 55


def test_probe_count_ceiling_however_long():
    lv = _alive()
    acts = _run(lv, T0 + 600, lambda t: 100, start=T0 + 5)
    pings = [t for t, a in acts if a == "ping"]
    assert len(pings) == lvm.PROBE_COUNT and [a for _, a in acts].count("down") == 1


def test_growing_counter_lifts_the_suspicion():
    lv = _alive()
    assert _step(lv, T0 + 40, 100) == "ping"
    assert _step(lv, T0 + 45, 160) == ""
    assert lv.state == "ok" and lv.pings == 0
    assert _run(lv, T0 + 80, lambda t: 160, start=T0 + 50) == []


def test_life_after_down_is_up_once_by_the_tick():
    lv = _alive()
    _run(lv, T0 + 60, lambda t: 100, start=T0 + 5)
    assert lv.state == "down"
    assert _step(lv, T0 + 65, 101) == "up"
    assert _step(lv, T0 + 70, 102) == ""


def test_a_word_is_life_and_up_comes_with_the_next_tick():
    lv = _alive()
    _run(lv, T0 + 60, lambda t: 100, start=T0 + 5)
    assert lv.state == "down"
    lvm.word(lv, T0 + 61)
    assert lv.state != "down" or lv.pending_up
    assert _step(lv, T0 + 65, 100) == "up", "«снова на связи» после слова отдаёт ближайший такт"
    assert _step(lv, T0 + 70, 100) == ""


def test_alive_returns_up_only_after_down():
    lv = _alive()
    assert lvm.alive(lv, T0 + 1) == ""
    _run(lv, T0 + 60, lambda t: 100, start=T0 + 5)
    assert lvm.alive(lv, T0 + 61) == "up"
    assert lvm.alive(lv, T0 + 62) == ""


def test_pong_with_own_nonce_is_life_a_foreign_one_is_not():
    lv = _alive()
    assert _step(lv, T0 + 40, 100) == "ping"
    n = lvm.ping(lv, T0 + 40)
    assert len(n) == 16 and all(c in "0123456789abcdef" for c in n)
    assert lvm.pong(lv, T0 + 41, "0" * 16) is False
    assert lv.state == "suspect", "чужой нонс снял подозрение"
    assert lvm.pong(lv, T0 + 42, n) is True
    assert lv.state == "ok"


def test_new_ping_gives_a_new_nonce():
    lv = _alive()
    assert lvm.ping(lv, T0) != lvm.ping(lv, T0 + 5)


def test_a_reset_counter_is_not_life():
    lv = _alive()
    assert _step(lv, T0 + 30, 5) == ""
    assert _step(lv, T0 + 40, 5) == "ping", "обнулённый счётчик засчитан жизнью"
    assert _step(lv, T0 + 45, 9) == "" and lv.state == "ok"


def test_an_unread_counter_is_not_life():
    """`rx = None` — счётчик не прочитан: это не жизнь второй стороны (после «недоступна» — не «снова на связи»)."""
    lv = _alive()
    _run(lv, T0 + 60, lambda t: 100, start=T0 + 5)
    assert lv.state == "down"
    for k in range(1, 10):
        assert _step(lv, T0 + 60 + 5 * k, None) == "", "непрочитанный счётчик дал «снова на связи»"


def test_an_unread_counter_is_not_silence():
    """`rx = None` — «не тишина»: одни непрочитанные такты не ведут к «недоступна» (не узнать ≠ нет)."""
    lv = _alive()
    acts = _run(lv, T0 + 300, lambda t: None, start=T0 + 5)
    assert "down" not in [a for _, a in acts], f"непрочитанный счётчик принят за тишину: {acts}"


def test_unread_ticks_finish_the_probes_already_started_but_do_not_give_down():
    """Подозрение началось по тишине, потом счётчик не читается: пробы (слова по каналу) досылаются, «недоступна»
    по непрочитанным тактам не наступает; прочитанный счётчик без роста продолжает с того же места."""
    lv = _alive()
    assert _step(lv, T0 + 40, 100) == "ping"
    acts = _run(lv, T0 + 200, lambda t: None, start=T0 + 45)
    assert [a for _, a in acts] == ["ping", "ping"], acts
    assert lv.state == "suspect"
    assert _step(lv, T0 + 205, 100) == "down", "прочитанный счётчик без роста после трёх проб без ответа"


def test_an_unread_counter_does_not_lose_the_word_after_down():
    lv = _alive()
    _run(lv, T0 + 60, lambda t: 100, start=T0 + 5)
    lvm.word(lv, T0 + 61)
    assert _step(lv, T0 + 65, None) == "up", "слово после «недоступна» потерялось на непрочитанном такте"


def _keepalives(seed, hours, lost=frozenset()):
    rnd = random.Random(seed)
    t, n, out = T0, 0, []
    while t < T0 + hours * 3600:
        t += rnd.uniform(25, 35)
        n += 1
        if n not in lost:
            out.append(t)
    return out


def _counter(arrivals, extra):
    return lambda t: 100 + 148 * sum(1 for a in arrivals if a <= t) + 92 * sum(1 for a in extra if a <= t)


@pytest.mark.parametrize("seed", range(3))
def test_one_lost_keepalive_never_gives_down(seed):
    arrivals = _keepalives(seed, 1, lost=set(range(7, 200, 7)))
    replies: list[float] = []
    lv = lvm.Liveness()
    acts = _run(lv, T0 + 3600, _counter(arrivals, replies), start=T0,
                answer=lambda t, a: replies.append(t + 0.3) if a == "ping" else None)
    assert "down" not in [a for _, a in acts], acts


@pytest.mark.parametrize("seed", range(3))
def test_an_idle_hour_with_a_healthy_peer_sends_no_probe(seed):
    lv = lvm.Liveness()
    assert _run(lv, T0 + 3600, _counter(_keepalives(seed, 1), []), start=T0) == []


def test_state_lives_only_in_memory():
    lv = lvm.Liveness()
    assert lv.state == "ok" and lv.last_rx == -1 and lv.pings == 0 and not lv.pending_up


# ── улики вместо зонда ───────────────────────────────────────────────────────

class _Probe:
    """Зонд наружу: счётчик вызовов и результат по очереди."""

    def __init__(self, *results):
        self.results = list(results) or ["ok"]
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.results[min(self.calls - 1, len(self.results) - 1)]


def _verdict(ev, now, rx, tx, probe, *, every=720.0, back_is_rx=False, fresh=True, minus=None):
    return ev.verdict(now, rx, tx, minus=minus or (lambda r, t: (r, t)), probe=probe, every=every,
                      on_traffic=lambda prev: "traffic-ok", back_is_rx=back_is_rx, fresh=fresh)


BIG = 1 << 20


def test_first_step_is_a_probe():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok")
    assert _verdict(ev, 0.0, 0, 0, p) == ("ok", "probe") and p.calls == 1
    assert evm.THRESHOLD == 4096


def test_return_traffic_proves_the_path_without_a_probe_gateway_side():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok")
    _verdict(ev, 0.0, 0, 0, p)
    got = _verdict(ev, 60.0, 0, BIG, p)                # шлюз: ответы — tx
    assert got == ("traffic-ok", "traffic") and p.calls == 1, "улика стоила зонда"


def test_server_side_reads_answers_from_rx():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok")
    _verdict(ev, 0.0, 0, 0, p, back_is_rx=True)
    assert _verdict(ev, 60.0, BIG, 0, p, back_is_rx=True) == ("traffic-ok", "traffic") and p.calls == 1


def test_demand_without_answers_is_probed_at_once():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok", "down", "down", "down")
    _verdict(ev, 0.0, 0, 0, p)
    for k in range(1, 4):
        got = _verdict(ev, 60.0 * k, BIG * k, 0, p)    # в линк шлют (rx), обратно тихо
        assert got == ("down", "probe")
    assert p.calls == 4, "спрос без ответа зондируется каждым шагом"


def test_idle_link_keeps_the_cached_verdict_until_the_rare_probe():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok", "down")
    _verdict(ev, 0.0, 0, 0, p)
    for t in (180.0, 360.0, 540.0, 719.0):
        assert _verdict(ev, t, 0, 0, p) == ("ok", "cache")
    assert p.calls == 1
    assert _verdict(ev, 720.0, 0, 0, p) == ("down", "probe") and p.calls == 2


def test_idle_probe_period_is_jittered():
    ev = evm.EvidenceProbe(jitter=lambda s: s * 0.6)
    p = _Probe("ok")
    _verdict(ev, 0.0, 0, 0, p)
    _verdict(ev, 360.0, 0, 0, p)
    assert p.calls == 1
    _verdict(ev, 460.0, 0, 0, p)
    assert p.calls == 2, "срок зонда не сдвинут функцией jitter"


def test_every_zero_probes_every_step():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok")
    for k in range(4):
        _verdict(ev, float(k), 0, 0, p, every=0)
    assert p.calls == 4


def test_counters_going_back_are_a_restart_and_a_probe():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok")
    _verdict(ev, 0.0, 0, BIG, p)
    _verdict(ev, 10.0, 0, 2 * BIG, p)
    calls = p.calls
    assert _verdict(ev, 20.0, 0, 0, p)[1] == "probe" and p.calls == calls + 1


def test_own_channel_is_subtracted_from_the_evidence():
    """Ответы своего канала (снимки, фиды) тем же линком — не трафик пользователей."""
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("down")
    _verdict(ev, 0.0, 0, 0, p, minus=lambda r, t: (r, 0))
    got = _verdict(ev, 60.0, 0, BIG, p, minus=lambda r, t: (r, 0))
    assert got[1] != "traffic", "ответы своего канала засчитаны уликой"


def test_below_threshold_is_not_evidence():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok")
    _verdict(ev, 0.0, 0, 0, p)
    assert _verdict(ev, 60.0, 0, evm.THRESHOLD - 1, p)[1] != "traffic"


def test_server_counts_evidence_only_with_a_fresh_handshake():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok", "down")
    _verdict(ev, 0.0, 0, 0, p, back_is_rx=True, fresh=False)
    assert _verdict(ev, 60.0, BIG, 0, p, back_is_rx=True, fresh=False)[1] != "traffic"


def test_reset_forgets_the_base():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("ok")
    _verdict(ev, 0.0, 0, 0, p)
    ev.reset()
    assert _verdict(ev, 1.0, 0, 0, p) == ("ok", "probe") and p.calls == 2
