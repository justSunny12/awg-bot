"""«Шлюз молчит» — голос сервера (шаг такта живости `slots.liveness`, `channel/silent.py`).

Вариант `link` — рукопожатия линка слота нет дольше 5 минут; `agent` — линк жив, а сессии канала нет дольше 10 минут.
Раз на эпизод, отметка «сказано» переживает перезапуск; отбой — только после сказанной тревоги; слот в сопряжении и
чужой линии не судится; РФ-доступ ни при чём; звук — настройка сервера «простой со звуком».

Цена ошибки: администратор не узнаёт, что шлюз пропал (шлюзу в это время сказать некому), или получает тревогу на
каждом коротком обрыве, после каждого перезапуска агента сервера, о слоте, который он сам сейчас меняет.
"""
from __future__ import annotations

import json
from datetime import timedelta

from awgbot.agent.slots import _slot
from awgbot.agent.slots.channel import SILENT_EVERY, silent
from tests5.slots._gw import again

from ._make import until

SILENT, HEARD = "evt_gateway_silent", "evt_gateway_heard"


def _gone(w, n=1):
    """Сессия закрыта и закрытие записано: «жива» гаснет раньше, чем поток сессии пишет «последний раз на связи»
    (по нему считается молчание агента) — часы двигать только после записи."""
    from awgbot.agent.kernel.state import State
    st = State(w.kernel, "st_slots", owner="slots", strict=True)
    return until(lambda: not w.slots.channel_alive(n) and not st.get(f"gwlink_session_{n}"))


def _said(w) -> list[tuple[str, str]]:
    return [k for k in w.events("slots").kinds() if k[0] in (SILENT, HEARD)]


def _put(w, key: str, n: int, value: object) -> None:
    from awgbot.agent.kernel.state import State
    with w.kernel.tx(immediate=True, owner="slots"):
        State(w.kernel, "st_slots", owner="slots", strict=True).put(f"{key}_{n}", json.dumps(value))


def _judge(w) -> None:
    """Такты живости без хода часов, пока одно суждение не пройдёт наверняка (суждение — раз в `SILENT_EVERY`)."""
    for _ in range(SILENT_EVERY):
        w.tick("slots.liveness")


def _wait(w, minutes: float, *, shake: bool = False, n: int = 1) -> None:
    """`minutes` с суждением каждую минуту; `shake` — линк всё это время рукопожимается."""
    for _ in range(int(minutes)):
        w.clock.shift(minutes=1)
        if shake:
            w.live(n)
        _judge(w)


def _alive(w, n=1):
    """Слот с живой сессией и свежим рукопожатием; отсчёт процесса — сейчас."""
    w.usable_slot(n)
    w.live(n)
    w.listen()
    conn, _ = w.session(n)
    _judge(w)
    return conn, w.gws[n]


# ── линк ─────────────────────────────────────────────────────────────────────

def test_a_fresh_handshake_is_not_silence_however_long(w):
    _alive(w)
    _wait(w, 20, shake=True)
    assert _said(w) == []


def test_a_link_quiet_past_five_minutes_is_told_once_per_episode(w):
    _alive(w)
    _wait(w, 4)
    assert _said(w) == [], "четыре минуты без рукопожатия — ещё не «молчит»"
    _wait(w, 2)
    assert _said(w) == [(SILENT, "link")]
    (ev,) = w.events("slots").of(SILENT)
    assert ev.fields["slot"] == {"id": 1, "name": "Pi1"}
    _wait(w, 30)
    assert _said(w) == [(SILENT, "link")], "тот же эпизод сказан дважды"


def test_a_short_drop_is_not_silence(w):
    _alive(w)
    _wait(w, 3)
    _wait(w, 10, shake=True)                              # рукопожатие вернулось до порога
    assert _said(w) == []


def test_the_link_is_told_with_the_rf_access_off(w):
    """РФ-доступ на голос сервера не влияет: у стенда маршрутизация выключена, тревога всё равно есть."""
    _alive(w)
    _wait(w, 6)
    assert _said(w) == [(SILENT, "link")]


def test_no_handshake_after_a_start_waits_five_minutes_of_this_process(w):
    """После старта интерфейс может ещё не знать рукопожатия — «не было» считается от первого такта процесса."""
    w.usable_slot(1)
    w.low.live.clear()                                    # ядро рукопожатия не знает
    _judge(w)
    _wait(w, 5)
    assert _said(w) == []
    _wait(w, 1)
    assert _said(w) == [(SILENT, "link")]


def test_an_unknown_handshake_is_not_judged(w):
    """Служба хоста не ответила (не «интерфейса нет») — рукопожатие не узнать, слот не судится."""
    _alive(w)
    w.peers_fail("show", code="unavailable", why="connect")
    _wait(w, 15)
    assert _said(w) == []


def test_a_handshake_lost_by_a_long_running_process_waits_five_minutes_from_the_loss(w):
    """Линк переподнят при живом агенте (смена ключей, переподнятие): ядро рукопожатия не знает, пока шлюз не
    постучится, — «не было» считается от такта, на котором его не стало, а не от старта процесса."""
    _alive(w)
    _wait(w, 20, shake=True)
    w.low.live.clear()                                    # интерфейс поднят заново: рукопожатия ядро не знает
    _judge(w)
    _wait(w, 4)
    assert _said(w) == [], "только что поднятый линк назван молчащим"
    w.live(1)                                             # шлюз постучался — отсчёт снят
    _judge(w)
    w.low.live.clear()
    _judge(w)
    _wait(w, 5)
    assert _said(w) == [], "отсчёт не снят вернувшимся рукопожатием"
    _wait(w, 1)
    assert _said(w) == [(SILENT, "link")]


def test_a_link_missing_from_the_kernel_is_silence_after_five_minutes(w):
    """Интерфейса линка в ядре нет (`iface.show` — `failed`): рукопожатия нет, а не «не узнать»."""
    _alive(w)
    w.peers_fail("show")
    _judge(w)
    _wait(w, 5)
    assert _said(w) == []
    _wait(w, 1)
    assert _said(w) == [(SILENT, "link")]


# ── агент ────────────────────────────────────────────────────────────────────

def test_a_live_link_without_a_session_is_told_after_ten_minutes_not_before(w):
    conn, _ = _alive(w)
    conn.close()
    assert _gone(w)
    _wait(w, 10, shake=True)
    assert _said(w) == [], "агент назван молчащим раньше 10 минут"
    _wait(w, 1, shake=True)
    assert _said(w) == [(SILENT, "agent")]
    _wait(w, 10)                                          # линк лёг следом — тот же эпизод
    assert _said(w) == [(SILENT, "agent")]


def test_the_agent_silence_counts_from_the_first_tick_after_a_restart(w):
    """Перезапуск агента сервера: сессий нет, пока шлюзы не войдут заново, — это не «агент шлюза молчит»."""
    conn, _ = _alive(w)
    conn.close()
    assert _gone(w)
    w.clock.shift(minutes=30)                             # сервер стоял полчаса, шлюз жив
    w.live(1)
    w2 = w.restart()
    _judge(w2)
    _wait(w2, 10, shake=True)
    assert _said(w2) == []
    _wait(w2, 1, shake=True)
    assert _said(w2) == [(SILENT, "agent")]


# ── отбой и перезапуск ───────────────────────────────────────────────────────

def test_the_gateway_back_clears_the_alarm_once(w):
    _alive(w)
    _wait(w, 6)
    assert _said(w) == [(SILENT, "link")]
    w.live(1)                                             # линк ожил, сессия жива
    _judge(w)
    assert _said(w) == [(SILENT, "link"), (HEARD, "")]
    (ev,) = w.events("slots").of(HEARD)
    assert ev.fields["slot"] == {"id": 1, "name": "Pi1"}
    _wait(w, 4, shake=True)
    assert _said(w) == [(SILENT, "link"), (HEARD, "")]


def test_a_fresh_link_without_a_session_does_not_clear(w):
    conn, _ = _alive(w)
    _wait(w, 11)                                          # линк мёртв: сказано, сессию снял такт живости
    assert _said(w) == [(SILENT, "link")] and _gone(w)
    _wait(w, 3, shake=True)
    assert _said(w) == [(SILENT, "link")], "отбой без сессии"


def test_no_clear_without_an_alarm(w):
    conn, gw = _alive(w)
    conn.close()
    assert _gone(w)
    _wait(w, 4, shake=True)
    w.session(1, again(gw))
    _wait(w, 4, shake=True)
    assert _said(w) == []


def test_a_restart_does_not_tell_the_same_episode_again_and_clears_it_on_return(w):
    _, gw = _alive(w)
    _wait(w, 6)
    assert _said(w) == [(SILENT, "link")]
    w2 = w.restart()
    w2.events("slots").clear()
    _judge(w2)
    _wait(w2, 10)
    assert _said(w2) == [], "перезапуск сказал тот же эпизод снова"
    w2.live(1)
    w2.listen()
    w2.session(1, again(gw))
    _judge(w2)
    assert _said(w2) == [(HEARD, "")]


# ── кто не судится ───────────────────────────────────────────────────────────

def test_a_slot_in_pairing_is_not_judged_and_its_alarm_is_taken_off(w):
    _alive(w)
    _wait(w, 6)
    assert _said(w) == [(SILENT, "link")]
    _put(w, "gw_join", 1, {"id": "j1", "kind": "replace", "state": "connected", "link_if": "", "port": 0, "cidr": ""})
    w.events("slots").clear()
    _wait(w, 15)
    assert _said(w) == [], "о слоте в замене сказано"
    assert [t for t, _ in w.events("slots").withdrawn] == [_slot.silent_thread(1)]


def test_a_new_slot_in_pairing_is_not_judged(w):
    w.usable_slot(1)
    _put(w, "gw_join", 1, {"id": "j1", "kind": "new", "state": "accepted", "link_if": "", "port": 0, "cidr": ""})
    _judge(w)
    _wait(w, 15)
    assert _said(w) == []


def test_a_slot_of_another_line_is_not_judged(w):
    w.transfer_slot(1)
    _judge(w)
    _wait(w, 15)
    assert _said(w) == []


def test_a_removed_slot_takes_its_alarm_off(w):
    _alive(w)
    _wait(w, 6)
    with w.admin_acts():
        w.slots.remove(1)
    assert _slot.silent_thread(1) in [t for t, _ in w.events("slots").withdrawn]


# ── звук и письмо ────────────────────────────────────────────────────────────

def test_the_sound_follows_the_server_setting(w):
    w.low.server_conf.update({"app.monitoring.service_failure_alert_loud": False})
    _alive(w)
    _wait(w, 6)
    assert _said(w) == [(SILENT, "link_calm")]


def test_the_alarm_mails_by_escalation_not_at_once():
    from awgbot.proto import events_load
    rec = events_load.catalog()[SILENT]
    for variant in ("link", "agent", "link_calm", "agent_calm"):
        r = rec.resolved(variant)
        assert r.escalate == timedelta(minutes=15) and not r.mail_now, variant
    assert rec.resolved("link").urgency == "critical" and rec.resolved("link_calm").urgency == "normal"
    assert (silent.LINK_S, silent.AGENT_S) == (300, 600)
