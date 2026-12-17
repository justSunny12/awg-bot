"""Факты такта (`observed`): месячный счёт линка, момент «линк лежит с»; перенос счёта с сервера (`month_merge`);
служба AWG шлюза (`peers.Service`: `alive`, `alive_refresh`, `restart`).

Цена ошибки: сброс счётчиков ядра при перезапуске линка обнуляет месяц — трафик шлюза в карточке занижен; перенос с
сервера дважды — месяц удвоен; «линк лежит с» сдвигается каждым тактом — простой не виден; молчание службы хоста
записано как «AWG лежит» — строка «сервер доступен» краснеет на ровном месте; перезапуск линка пересобирает
обвязку — рвётся всё, а не только линк.
"""
from __future__ import annotations

from datetime import datetime

from tests5.kit import refused

from ._make import LINK_IF, Scene, host_stand, make_probe, peers_of, refusal, restart


def _obs(st, **kw):
    return st.api.observed(make_probe(st.clock, **kw))


# ── месяц ────────────────────────────────────────────────────────────────────
def test_the_month_grows_by_the_counter_deltas(tmp_path):
    st, _ = host_stand(tmp_path)
    a = _obs(st, rx=100, tx=200)
    assert a.month == st.clock.now().strftime("%Y-%m")
    st.clock.shift(minutes=3)
    b = _obs(st, rx=150, tx=260)
    assert (b.month_rx - a.month_rx, b.month_tx - a.month_tx) == (50, 60)
    assert st.api.link() == b


def test_a_counter_reset_adds_the_new_value_instead_of_going_negative(tmp_path):
    st, _ = host_stand(tmp_path)
    _obs(st, rx=100, tx=200)
    a = _obs(st, rx=150, tx=260)
    b = _obs(st, rx=30, tx=40)                              # линк перезапущен: счётчики ядра с нуля
    assert (b.month_rx - a.month_rx, b.month_tx - a.month_tx) == (30, 40)


def test_unread_counters_are_not_counted_as_zeros(tmp_path):
    """Ядро не ответило — счётчики не прочитаны, а не нули: иначе следующий замер досчитал бы их дважды."""
    from dataclasses import replace
    st, _ = host_stand(tmp_path)
    a = _obs(st, rx=100, tx=200)
    p = make_probe(st.clock)
    st.api.observed(replace(p, link=replace(p.link, handshake="unknown", up=False, alive=False)))
    b = _obs(st, rx=150, tx=260)
    assert (b.month_rx - a.month_rx, b.month_tx - a.month_tx) == (50, 60), "непрочитанный замер вошёл в счёт"


def test_a_new_month_starts_the_count_over(tmp_path):
    st, _ = host_stand(tmp_path)
    _obs(st, rx=100, tx=200)
    jan = _obs(st, rx=5000, tx=6000)
    st.clock.set(datetime(2026, 2, 1, 12, 0, tzinfo=st.clock.now().tzinfo))
    feb = _obs(st, rx=5010, tx=6010)
    assert feb.month == "2026-02" and feb.month != jan.month
    assert feb.month_rx <= 10 and feb.month_tx <= 10, "январь перенесён в февраль"


def test_the_server_figures_continue_the_month_once(tmp_path):
    st, _ = host_stand(tmp_path)
    a = _obs(st, rx=100, tx=200)
    assert st.api.month_merge(a.month, 1000, 2000) is True
    b = _obs(st, rx=100, tx=200)
    assert b.month_rx >= 1000 and b.month_tx >= 2000, "цифры сервера не продолжили счёт"
    assert st.api.month_merge(a.month, 1000, 2000) is False, "перенос второй раз за месяц"
    c = _obs(st, rx=100, tx=200)
    assert c.month_rx < 2000, "месяц удвоен повторным переносом"


def test_the_merged_figures_are_seen_by_the_link_without_a_new_tick(tmp_path):
    """Перенесённое видно в `link()` сразу: копия настроек шлёт серверу счёт из него следом за переносом, и
    прежний замер лёг бы на сервере поверх сохранённого счёта. Прочие поля линка — те же; второй перенос ничего не
    меняет."""
    from dataclasses import replace
    st, _ = host_stand(tmp_path)
    a = _obs(st, rx=100, tx=200)
    assert st.api.month_merge(a.month, 1000, 2000) is True
    b = st.api.link()
    assert (b.month, b.month_rx, b.month_tx) == (a.month, a.month_rx + 1000, a.month_tx + 2000)
    assert replace(b, month_rx=a.month_rx, month_tx=a.month_tx) == a, "перенос задел другие поля линка"
    assert st.api.month_merge(a.month, 1000, 2000) is False
    assert st.api.link() == b, "отказ переноса изменил факты"


def test_a_tick_with_unread_counters_started_before_the_merge_keeps_the_merged_figures(tmp_path):
    """Обход с непрочитанными счётчиками начат до переноса, записан после: счёт месяца в фактах — из накопителя,
    а не снятый в начале обхода."""
    from dataclasses import replace
    st, _ = host_stand(tmp_path)
    a = _obs(st, rx=100, tx=200)
    p = make_probe(st.clock)
    stale = replace(p, link=replace(p.link, handshake="unknown", up=False, alive=False, month=a.month,
                                    month_rx=a.month_rx, month_tx=a.month_tx))
    assert st.api.month_merge(a.month, 1000, 2000) is True
    st.api.observed(stale)
    b = st.api.link()
    assert (b.month_rx, b.month_tx) == (a.month_rx + 1000, a.month_tx + 2000), "перенесённое затёрто обходом"


def test_merged_figures_before_any_tick_are_seen_by_the_link(tmp_path):
    st, _ = host_stand(tmp_path)
    month = st.clock.now().strftime("%Y-%m")
    assert st.api.month_merge(month, 1000, 2000) is True
    b = st.api.link()
    assert (b.month, b.month_rx, b.month_tx) == (month, 1000, 2000)


def test_figures_of_another_month_are_not_merged(tmp_path):
    st, _ = host_stand(tmp_path)
    _obs(st)
    assert st.api.month_merge("2025-12", 1000, 2000) is False


def test_a_refused_merge_leaves_the_last_tick_as_it_was(tmp_path):
    """Цифры прошлого месяца пришли уже в новом: перенос отклонён, факты такта — как записал такт (новый месяц
    с нуля начнёт следующий замер, а не отказ переноса)."""
    st, _ = host_stand(tmp_path)
    jan = _obs(st, rx=100, tx=200)
    st.clock.set(datetime(2026, 2, 1, 12, 0, tzinfo=st.clock.now().tzinfo))
    assert st.api.month_merge(jan.month, 1000, 2000) is False
    assert st.api.link() == jan


def test_the_last_tick_survives_an_agent_restart(tmp_path):
    st, scene = host_stand(tmp_path)
    _obs(st, rx=100, tx=200)
    seen = _obs(st, rx=300, tx=500)
    assert restart(st, scene).api.link() == seen


# ── peers.Service ────────────────────────────────────────────────────────────
def test_alive_before_any_tick_is_not_measured(tmp_path):
    st, scene = host_stand(tmp_path)
    got = peers_of(st).alive()
    assert got.ok is None and got.down_since is None
    assert scene.host.calls == [], "живость без замера ходила к хосту"


def test_alive_follows_the_tick_and_down_since_is_kept_from_the_first_down(tmp_path):
    st, scene = host_stand(tmp_path)
    peers = peers_of(st)
    _obs(st, up=True)
    assert (peers.alive().ok, peers.alive().down_since) == (True, None)
    st.clock.shift(minutes=3)
    first_down = st.clock.moment()
    _obs(st, up=False, alive=False)
    st.clock.shift(minutes=3)
    _obs(st, up=False, alive=False)
    got = peers.alive()
    assert got.ok is False and got.down_since == first_down, "«лежит с» сдвинулся тактом"
    st.clock.shift(minutes=3)
    _obs(st, up=True)
    assert (peers.alive().ok, peers.alive().down_since) == (True, None)
    calls = len(scene.host.calls)
    peers.alive()
    assert len(scene.host.calls) == calls


def test_down_since_survives_the_refresh_button_and_an_unread_tick(tmp_path):
    """Живость — свой ключ: кнопка «обновить» двигает итог и момент, «лежит с» держит; такт, где служба хоста
    молчала, живость не трогает."""
    from dataclasses import replace
    st, _ = host_stand(tmp_path)
    peers = peers_of(st)
    _obs(st, up=True)
    st.clock.shift(minutes=3)
    first_down = st.clock.moment()
    _obs(st, up=False, alive=False)
    st.clock.shift(minutes=1)
    peers.alive_refresh()
    got = peers.alive()
    assert got.ok is True and got.at == st.clock.moment() and got.down_since == first_down, got
    st.clock.shift(minutes=3)
    p = make_probe(st.clock)
    st.api.observed(replace(p, link=replace(p.link, handshake="unknown", up=False, alive=False)))
    assert peers.alive() == got, "такт без прочитанного линка сдвинул живость"
    st.clock.shift(minutes=3)
    _obs(st, up=False, alive=False)
    assert peers.alive().down_since == first_down, "«лежит с» сдвинулся после кнопки"


def test_alive_refresh_measures_the_link_now(tmp_path):
    st, scene = host_stand(tmp_path)
    peers = peers_of(st)
    got = peers.alive_refresh()
    assert got.ok is True and got.at is not None
    assert {"iface": LINK_IF} in scene.calls("iface.show")


def test_a_silent_host_on_refresh_is_not_a_dead_awg_and_writes_nothing(tmp_path):
    st, scene = host_stand(tmp_path)
    peers = peers_of(st)
    _obs(st, up=True)
    before = peers.alive()
    st.clock.shift(minutes=1)
    # молчание — `unavailable`; `failed` у `iface.show` по договору ядра — «интерфейса нет», то есть «лежит»
    scene.fail("iface.show", refusal("iface.show", "unavailable", "connect"), times=5)
    assert peers.alive_refresh() == before, "молчание службы хоста — «AWG лежит»"
    assert peers.alive() == before, "замер записан при молчащей службе хоста"


def test_restart_restarts_only_the_link(tmp_path):
    st, scene = host_stand(tmp_path)
    peers_of(st).restart()
    assert scene.calls("iface.restart") == [{"iface": LINK_IF}]
    assert "link.gw_reassert" not in scene.ops(), "перезапуск линка пересобрал обвязку"


def test_a_refused_restart_is_the_common_host_refusal(tmp_path):
    scene = Scene()
    scene.fail("iface.restart", times=1)
    st, _ = host_stand(tmp_path, scene)
    e = refused(peers_of(st).restart)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "iface.restart")
