"""Списки VPN-транзита: своя задача (такт и кнопка), счёт провалов и событие, молчание при фидах от канала.

Цена ошибки: шлюз при живом канале ещё и сам качает списки — лишний запрос наружу каждые шесть часов
(маячок и трафик); строго периодический такт без сдвига выглядит маячком; один случайный провал будит
администратора, а серия провалов не говорит ничего; ручной успех не сбрасывает счёт — тревога после
единственного следующего провала.
"""
from __future__ import annotations

from awgbot.agent.gw.lan.model import FAILS_TO_TELL, FEEDS_FRESH_S, LISTS_EVERY_S
from awgbot.agent.kernel.sched import Every
from tests5.kit import FakeClock

from ._make import Scene, handler, lan_stand, lists_word

EVT = "evt_gateway_transit_lists_failed"


def test_the_lists_tick_is_a_jittered_network_job_of_its_period(tmp_path):
    st, _, _ = lan_stand(tmp_path)
    job = st.sched.jobs["gw.lan.lists"]
    when = job.when() if callable(job.when) else job.when
    assert when == Every(LISTS_EVERY_S)
    assert job.network is True, "такт ходит в сеть — обязан быть сетевым"
    assert job.jitter == LISTS_EVERY_S * 40 // 100, "сдвиг такта списков — не 40 % периода"


def test_the_own_task_runs_the_helper_when_the_channel_is_down(tmp_path):
    clock = FakeClock()
    st, scene, _ = lan_stand(tmp_path, Scene(clock, online=False))
    st.tick("gw.lan.lists")
    assert scene.lists_runs == [False], "без канала своя задача не пошла за списками"


def test_the_own_task_keeps_silent_while_the_channel_carries_fresh_feeds(tmp_path):
    """Живая сессия с однажды применёнными фидами — такт молчит, сколько бы сервер ни молчал: неизменные фиды он не
    шлёт, и «давно не приходили» не повод идти наружу с локального адреса (4.2.0)."""
    clock = FakeClock()
    st, scene, part = lan_stand(tmp_path, Scene(clock, online=True))
    handler(part, "lists")(lists_word())
    runs = list(scene.lists_runs)
    st.tick("gw.lan.lists")
    assert scene.lists_runs == runs, "фиды возит канал — а своя задача всё равно пошла наружу"
    clock.shift(seconds=FEEDS_FRESH_S + 60)
    st.tick("gw.lan.lists")
    assert scene.lists_runs == runs, "сессия жива — а такт пошёл наружу, потому что сервер давно молчит"


def test_the_own_task_goes_when_the_session_is_gone_and_the_reserve_is_over(tmp_path):
    """Сессии нет — такт молчит ещё `FEEDS_FRESH_S` от последнего контакта канала (закрытие сессии), дальше качает
    сам: короткий обрыв не отправляет локальный адрес наружу (4.2.0)."""
    clock = FakeClock()
    st, scene, part = lan_stand(tmp_path, Scene(clock, online=True))
    handler(part, "lists")(lists_word())
    runs = len(scene.lists_runs)
    clock.shift(hours=2)
    scene.online = False
    part.closed()
    clock.shift(seconds=FEEDS_FRESH_S - 60)
    st.tick("gw.lan.lists")
    assert scene.lists_runs[runs:] == [], "запас после закрытия сессии не выдержан"
    clock.shift(seconds=120)
    st.tick("gw.lan.lists")
    assert scene.lists_runs[runs:] == [False], "сессии нет и запас вышел — а своя задача молчит"


def test_the_button_while_the_channel_carries_still_goes(tmp_path):
    """Кнопка качает всегда (4.2.0): «возит канал» относится только к своей задаче по расписанию."""
    clock = FakeClock()
    st, scene, part = lan_stand(tmp_path, Scene(clock, online=True))
    handler(part, "lists")(lists_word())
    got = st.api.lists_refresh()
    assert (got.ok, got.why) == (True, "") and scene.lists_runs[-1] is False, "кнопка при живом канале не пошла"


def test_the_first_lists_run_is_asked_of_the_scheduler_two_to_five_minutes_after_start(tmp_path):
    st, _, _ = lan_stand(tmp_path)
    (start,) = [s for s in st.built.starts if s.name == "gw.lan.first"]
    start.run()
    assert st.sched.requests == [("after", "gw.lan.lists", 120, 180)], "первый поход за списками — не через 2–5 мин"


def test_a_successful_refresh(tmp_path):
    st, scene, _ = lan_stand(tmp_path, Scene(FakeClock(), online=False))
    got = st.api.lists_refresh()
    assert (got.ok, got.why) == (True, "")
    assert scene.lists_runs == [False]


def test_a_refused_helper_is_a_failure_with_the_system_text(tmp_path):
    scene = Scene(FakeClock(), online=False)
    scene.lists_end = ("refused", "feed_fetch")
    st, scene, _ = lan_stand(tmp_path, scene)
    got = st.api.lists_refresh()
    assert (got.ok, got.why) == (False, "failed") and got.detail, "текст системы потерян"


def test_a_busy_helper_is_named_busy(tmp_path):
    scene = Scene(FakeClock(), online=False)
    scene.refuse("lan.lists_refresh", "busy", "job")
    st, _, _ = lan_stand(tmp_path, scene)
    got = st.api.lists_refresh()
    assert (got.ok, got.why) == (False, "busy")


def test_a_missing_helper_is_named_no_helper(tmp_path):
    scene = Scene(FakeClock(), online=False)
    scene.refuse("lan.lists_refresh", "unavailable", "script")
    st, _, _ = lan_stand(tmp_path, scene)
    got = st.api.lists_refresh()
    assert (got.ok, got.why) == (False, "no_helper")


def test_failures_in_a_row_are_told_once_at_the_threshold(tmp_path):
    scene = Scene(FakeClock(), online=False)
    scene.lists_end = ("refused", "feed_fetch")
    st, _, _ = lan_stand(tmp_path, scene)
    for _ in range(FAILS_TO_TELL - 1):
        st.tick("gw.lan.lists")
    assert st.events.kinds() == [], "один провал — уже тревога"
    st.tick("gw.lan.lists")
    assert st.events.kinds() == [(EVT, "")]
    fields = dict(st.events.of(EVT)[0].fields)
    assert fields["reason"] == "failed" and fields.get("os"), "причина не кодом или без текста системы"


def test_a_manual_success_resets_the_count(tmp_path):
    scene = Scene(FakeClock(), online=False)
    scene.lists_end = ("refused", "feed_fetch")
    st, scene, _ = lan_stand(tmp_path, scene)
    st.tick("gw.lan.lists")
    scene.lists_end = ("ok", None)
    assert st.api.lists_refresh().ok is True
    scene.lists_end = ("refused", "feed_fetch")
    st.tick("gw.lan.lists")
    assert st.events.kinds() == [], "ручной успех не сбросил счёт провалов"


def test_failures_of_the_button_are_counted_but_never_told(tmp_path):
    """Итог кнопки человек видит на экране: два неудачных нажатия подряд — без уведомления сверх показанного (4.2.0:
    событие — только из задачи по расписанию). Счёт кнопка ведёт: следующий провал такта — уже не второй, а третий."""
    scene = Scene(FakeClock(), online=False)
    scene.lists_end = ("refused", "feed_fetch")
    st, _, _ = lan_stand(tmp_path, scene)
    for _ in range(FAILS_TO_TELL + 1):
        assert st.api.lists_refresh().ok is False
    assert st.events.kinds() == [], "провалы кнопки выпустили уведомление"
    st.tick("gw.lan.lists")
    assert st.events.kinds() == [], "провал такта после серии кнопки сказан как первый в серии"


def test_a_failure_of_the_button_then_of_the_tick_is_told_by_the_tick(tmp_path):
    """Кнопка не прошла, затем не прошёл такт — провал такта стал вторым подряд: событие (4.2.0)."""
    scene = Scene(FakeClock(), online=False)
    scene.lists_end = ("refused", "feed_fetch")
    st, _, _ = lan_stand(tmp_path, scene)
    for _ in range(FAILS_TO_TELL - 1):
        st.api.lists_refresh()
    st.tick("gw.lan.lists")
    assert st.events.kinds() == [(EVT, "")]


def test_a_busy_lists_job_is_not_a_failure_in_a_row(tmp_path):
    """Задание списков у службы хоста пережило срок ожидания и ещё идёт: следующая попытка получает `busy` — это не
    провал (списки обновляет идущее задание), и «не обновились дважды» с причиной `busy` не приходит."""
    scene = Scene(FakeClock(), online=False)
    scene.lists_end = ("refused", "feed_fetch")
    st, scene, _ = lan_stand(tmp_path, scene)
    st.tick("gw.lan.lists")                                      # провал 1
    scene.refuse("lan.lists_refresh", "busy", "job")
    for _ in range(3):
        st.tick("gw.lan.lists")
    assert st.events.kinds() == [], "«занято» засчитано провалом"
    scene.allow("lan.lists_refresh")
    st.tick("gw.lan.lists")                                      # провал 2
    assert st.events.kinds() == [(EVT, "")], "«занято» сбросило счёт провалов"
    assert dict(st.events.of(EVT)[0].fields)["reason"] == "failed"
