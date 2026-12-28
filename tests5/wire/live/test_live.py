"""Улики вместо зонда постоянного линка (`wire/live/evidence.py`).

Цена ошибки: зонд наружу, когда путь уже доказан трафиком, — сигнатура без пользы; строго периодический зонд в
простое — метроном; ответы своего канала, принятые за трафик пользователей, — мёртвый путь выглядит живым.
"""
from __future__ import annotations

from awgbot.agent.wire.live import evidence as evm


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


# ── зонд заново после неудачи ────────────────────────────────────────────────

def test_a_failed_result_is_probed_again_before_the_idle_term_when_the_caller_asks():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("down", "down", "ok", "ok")

    def step(now, tx=0):
        return ev.verdict(now, 0, tx, minus=lambda r, t: (r, t), probe=p, every=720.0, on_traffic=lambda prev: "ok",
                          back_is_rx=False, again=lambda last: last == "down")
    assert [step(0.0), step(60.0), step(120.0)] == [("down", "probe"), ("down", "probe"), ("ok", "probe")]
    assert step(180.0) == ("ok", "cache") and p.calls == 3, "после удачи срок простоя не вернулся"
    assert step(120.0 + 720.0) == ("ok", "probe"), "срок простоя после удачи — не полный"


def test_without_the_ask_a_failed_result_waits_for_the_idle_term():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("down", "ok")
    _verdict(ev, 0.0, 0, 0, p)
    assert _verdict(ev, 60.0, 0, 0, p) == ("down", "cache") and p.calls == 1


def test_return_traffic_outweighs_the_ask_to_probe_again():
    ev = evm.EvidenceProbe(jitter=lambda s: s)
    p = _Probe("down")
    for now, tx in ((0.0, 0), (60.0, BIG)):
        got = ev.verdict(now, 0, tx, minus=lambda r, t: (r, t), probe=p, every=720.0, on_traffic=lambda prev: "ok",
                         back_is_rx=False, again=lambda last: last == "down")
    assert got == ("ok", "traffic") and p.calls == 1
