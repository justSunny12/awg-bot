"""Вердикты проверок VPN-транзита в шаге такта (`observe`): трафик и DNS с роутера по счётчикам таблицы, списки,
резолвер, таблица `awg_lan`.

Цена ошибки: роутер сутки не шлёт локальную сеть через шлюз (DHCP роутера раздал другой DNS, правило снято) — а
проверка зелёная, и серия «VPN-транзит неисправен» не начинается; первый такт после перезапуска агента называет
нормой то, что ещё не с чем сравнить; пустые списки, упавший резолвер или снесённая цепочка таблицы проходят как
норма — у всей локальной сети VPN-транзит молча не работает.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.gw.lan.model import ROUTER_SILENT_S

from ._make import at_of, check, lan_stand, probe


def _verdicts(st, *codes):
    _, checks = st.api.observe(probe())
    return {code: check(checks, code) for code in codes}


# ── трафик и DNS с роутера ───────────────────────────────────────────────────
def test_the_first_tick_cannot_judge_the_router_counters_and_the_next_with_growth_is_normal(tmp_path):
    """Первый такт сравнивать не с чем — «не проверено» (ждёт первого такта), а не норма и не «молчит»."""
    st, scene, _ = lan_stand(tmp_path)
    scene.packets(lan=10, dns=5)
    got = _verdicts(st, "lan_traffic", "lan_dns")
    for code, c in got.items():
        assert c.ok is None and c.note is not None and c.note.code == "first_tick", f"{code} на первом такте: {c}"
    st.clock.shift(minutes=5)
    scene.packets(lan=3, dns=2)
    got = _verdicts(st, "lan_traffic", "lan_dns")
    for code, c in got.items():
        assert c.ok is True, f"{code}: счётчик вырос — а проверка {c}"


def test_router_silence_past_the_limit_is_red_with_the_moment_it_began(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.packets(lan=10, dns=5)
    _verdicts(st, "lan_traffic")                                    # первый такт
    st.clock.shift(minutes=5)
    scene.packets(lan=1, dns=1)
    grew_at = st.clock.now()
    assert _verdicts(st, "lan_traffic")["lan_traffic"].ok is True
    st.clock.shift(seconds=ROUTER_SILENT_S - 60)
    got = _verdicts(st, "lan_traffic", "lan_dns")
    assert got["lan_traffic"].ok is True and got["lan_dns"].ok is True, f"тишина короче порога названа отказом: {got}"
    st.clock.shift(seconds=120)
    got = _verdicts(st, "lan_traffic", "lan_dns")
    for code, c in got.items():
        assert c.ok is False, f"{code}: роутер молчит дольше порога — а проверка {c}"
        assert c.note is not None and c.note.code == "silent", c.note
        assert at_of(c.note.since) == grew_at, f"{code}: «молчит с» — не момент последнего роста"


def test_router_traffic_and_router_dns_are_judged_apart(tmp_path):
    """DNS с роутера идёт, а заворот пакетов встал (правило маршрута на роутере снято) — красный только заворот."""
    st, scene, _ = lan_stand(tmp_path)
    scene.packets(lan=10, dns=5)
    _verdicts(st, "lan_traffic")
    st.clock.shift(seconds=ROUTER_SILENT_S + 60)
    scene.packets(dns=4)
    got = _verdicts(st, "lan_traffic", "lan_dns")
    assert got["lan_traffic"].ok is False, f"заворот стоит дольше порога — а проверка {got['lan_traffic']}"
    assert got["lan_dns"].ok is True, f"DNS с роутера растёт — а проверка {got['lan_dns']}"


# ── списки, резолвер, таблица ────────────────────────────────────────────────
def test_lists_in_place_are_green_and_empty_lists_are_missing(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    assert _verdicts(st, "lists")["lists"].ok is True, "списки на месте — а проверка не зелёная"
    scene.lists_state = replace(scene.lists_state, domains=0, nets=0)
    c = _verdicts(st, "lists")["lists"]
    assert c.ok is False, f"списки пусты — а проверка {c}"
    assert c.note is not None and c.note.code == "missing", c.note


def test_a_resolver_that_is_down_is_red_and_the_upstream_is_not_judged(tmp_path):
    """Резолвер локальной сети лежит — красная проверка резолвера; апстрим без него не судят (не «работает» и не
    «молчит» по статистике лежащего резолвера)."""
    st, scene, _ = lan_stand(tmp_path)
    scene.stats(100, 2)
    got = _verdicts(st, "resolver", "upstream")
    assert got["resolver"].ok is True and got["upstream"].ok is True, f"опора: резолвер и апстрим живы — {got}"
    scene.resolver = "inactive"
    got = _verdicts(st, "resolver", "upstream")
    assert got["resolver"].ok is False, f"резолвер лежит — а проверка {got['resolver']}"
    assert got["resolver"].note is not None and got["resolver"].note.code == "down", got["resolver"].note
    assert got["upstream"].ok is None, f"резолвер лежит — а апстрим судили: {got['upstream']}"
    assert got["upstream"].note is not None and got["upstream"].note.code == "down", got["upstream"].note


def test_an_unread_resolver_is_unknown_not_down(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.refuse("lan.resolver_bind", "unavailable", "connect")
    c = _verdicts(st, "resolver")["resolver"]
    assert c.ok is None and c.note is not None and c.note.code == "unread", f"резолвер не прочитан — а проверка {c}"


def test_a_lan_table_without_its_prerouting_chain_is_not_whole(tmp_path):
    """Таблица `awg_lan` есть, а цепочки заворота в ней нет — заворачивать нечем: таблица не норма (и списки в ней
    не работают)."""
    st, scene, _ = lan_stand(tmp_path)
    assert _verdicts(st, "lan_table")["lan_table"].ok is True, "опора: таблица целая — а проверка не зелёная"
    scene.lan_chains = ("forward",)
    got = _verdicts(st, "lan_table", "lists")
    assert got["lan_table"].ok is False, f"цепочки заворота нет — а таблица {got['lan_table']}"
    assert got["lists"].ok is not True, "таблица без заворота — а списки названы работающими"


def test_silence_counts_from_the_last_growth_not_from_the_last_tick(tmp_path):
    """Каждый такт без роста не сдвигает «молчит с»: иначе при такте раз в 10 минут тишина не набралась бы никогда."""
    st, scene, _ = lan_stand(tmp_path)
    scene.packets(lan=10, dns=5)
    _verdicts(st, "lan_traffic")
    for _ in range(int(ROUTER_SILENT_S // 3600) + 1):
        st.clock.shift(hours=1)
        last = _verdicts(st, "lan_traffic")["lan_traffic"]
    assert last.ok is False, "тишина, набранная частыми тактами, не названа отказом"


def test_a_step_of_the_clock_after_the_boot_is_not_the_silence_of_the_router(tmp_path):
    """Шлюз без часов реального времени простоял двое суток: первый такт — по отставшим часам, затем синхронизация.
    Простой — не молчание роутера; настоящая тишина после шага считается как всегда."""
    st, scene, _ = lan_stand(tmp_path)
    ctx, mono = st.api._ctx, [100.0]
    ctx.monotonic = lambda: mono[0]
    scene.packets(lan=10, dns=5)
    _verdicts(st, "lan_traffic")
    st.clock.shift(seconds=2 * ROUTER_SILENT_S)           # шаг часов: монотонные прошли пять минут
    mono[0] += 300
    got = _verdicts(st, "lan_traffic", "lan_dns")
    assert got["lan_traffic"].ok is True and got["lan_dns"].ok is True, f"шаг часов назван молчанием: {got}"
    st.clock.shift(seconds=ROUTER_SILENT_S)
    mono[0] += ROUTER_SILENT_S
    assert _verdicts(st, "lan_traffic")["lan_traffic"].ok is False
