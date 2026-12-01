"""Такты монитора: период из настройки со сдвигом 40 %, первый — на старте, ходит в сеть; снимок — по требованию,
будится нижними.

Цена ошибки: такт без сдвига — проба выхода наружу строго по часам, маячок с адреса локальной сети; период не
пересчитан после правки — монитор до перезапуска идёт прежним шагом; первый такт через период — три минуты после
старта панель пуста и тревоги молчат; снимок будится своим коммитом — бесконечный круг снимков.
"""
from __future__ import annotations

from awgbot.agent.gw.mon.model import MONITOR_MINUTES
from awgbot.agent.kernel.sched import Every, OnDemand

from ._make import PUSH, TICK, WAKE, job, mon_stand, refusal, tick


def test_the_tick_runs_every_monitor_period_with_a_40_percent_spread_from_the_start(tmp_path):
    st, _ = mon_stand(tmp_path)
    j = job(st, TICK)
    assert st.sched.when(TICK) == Every(seconds=180)
    assert j.network is True and j.jitter == 72, f"сдвиг такта: {j.jitter}"
    assert j.at_start is True, "первый такт — не на старте"
    assert MONITOR_MINUTES in j.rethink


def test_the_period_follows_the_setting_without_a_restart(tmp_path):
    st, _ = mon_stand(tmp_path, settings={"app.gateway.monitor_minutes": 5})
    assert st.sched.when(TICK) == Every(seconds=300)
    st.conf.change("app.gateway.monitor_minutes", 10)
    assert TICK in st.sched.rethought, "правка периода не пересчитала расписание"
    assert st.sched.when(TICK) == Every(seconds=600)


def test_the_snapshot_tick_is_on_demand_and_woken_by_the_lower_modules_only(tmp_path):
    st, _ = mon_stand(tmp_path)
    j = job(st, PUSH)
    assert st.sched.when(PUSH) == OnDemand()
    assert set(j.wake) == WAKE, f"будят снимок: лишние {sorted(set(j.wake) - WAKE)}, нет {sorted(WAKE - set(j.wake))}"
    assert "gw.mon" not in j.wake


def test_the_monitor_declares_exactly_its_two_ticks(tmp_path):
    st, _ = mon_stand(tmp_path)
    assert {j.name for j in st.built.jobs} == {TICK, PUSH}


def test_the_tick_is_not_woken_by_commits(tmp_path):
    """Такт монитора идёт по расписанию: коммит соседа его не гонит (проба наружу по чужому поводу — маячок)."""
    st, _ = mon_stand(tmp_path)
    st.commit_of("gw.channel")
    st.commit_of("gw.host")
    assert TICK not in st.sched.woken()


def test_the_tick_asks_the_bot_about_telegram_only_with_the_adapter_on(tmp_path):
    """Бот говорит о Telegram сам, когда связь сменилась, а агент узнаёт это только вопросом — на каждом такте."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    assert scene.ops().count("channels.telegram.adapter_up") == 1
    scene.clear()
    scene.bot_on = False
    tick(st, scene)
    assert "channels.telegram.adapter_up" not in scene.ops(), "бота нет, а его переспрашивают"


def test_a_refused_ask_of_the_bot_does_not_cancel_the_document_and_the_settings_backup(tmp_path):
    from awgbot.proto.errors import ApiError
    st, scene = mon_stand(tmp_path)
    scene.telegram.reset("adapter_up").raises("adapter_up", ApiError("unavailable", {"via": "bot"}))
    tick(st, scene)
    assert scene.ops()[-2:] == ["gw.cfg.tick", "gw.keep.tick"], "отказ переспроса сорвал хвост такта"
    scene.clear()
    scene.telegram.reset("adapter").raises("adapter", refusal("unit.adapter"))
    tick(st, scene)
    assert scene.ops()[-2:] == ["gw.cfg.tick", "gw.keep.tick"], "отказ чтения адаптера сорвал хвост такта"
