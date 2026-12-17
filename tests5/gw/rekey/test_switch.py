"""Переключение (`link_go`), отсчёт `SWITCH_S`, фиксация первым словом сервера, поиск рабочего конфига.

Подтверждение может потеряться ровно в момент переключения — решает сервер, а шлюз держит оба конфига и ищет
живой. Цена ошибки: шлюз, который не вернулся сам и не нашёл рабочий конфиг, — мёртвый линк, мёртвый канал и
РФ-доступ у всех до визита к шлюзу; «вернул прежние» дважды; поиск, который дёргает линк каждые три минуты сутки
напролёт; «✅ новые ключи» при стоящем прежнем конфиге — сервер уходит на ключи, которых у шлюза нет.
"""
from __future__ import annotations

import threading
from datetime import timedelta

from awgbot.agent.gw.host.model import LinkPeer
from awgbot.agent.gw.rekey import model as rekey_model

from ._make import (ADDR, ALLOWED, ENDPOINT, FAILED, K_NEW, K_OLD, NEW, PSK_NEW, PSK_OLD, RID, SERVER, SRV_NEW,
                    SRV_OLD, STANDING, SWITCHED, invited, keys_of, next_word, server_word, switched, ticks)


def _go(w, rid=RID):
    w.p.word("link_go", server_word("link_go", {"id": rid}))


def _back(w):
    """Переключились, ответа сервера нет `SWITCH_S`: такт вернул прежние."""
    switched(w.st, w.p)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.p.tick()
    assert w.p.api.state().phase == "back"


def _events(w):
    return [e.kind for e in w.st.events.emitted]


def test_an_auto_change_going_back_by_the_tick_tells_the_person_nothing(w):
    """Довоз I1 без ответа сервера `SWITCH_S` возвращает прежние ключи молча — итоги только у смены без `auto`."""
    w.p.word("link_next", next_word(auto="i1"))
    _go(w)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.p.tick()
    assert w.p.api.state().phase == "back" and w.scene.switched_keys()[-1].priv == K_OLD
    assert _events(w) == [], "смена с auto сказала человеку итог возврата"


def test_link_go_puts_the_new_keys_on_the_standing_config(w):
    """Новые ключи, PSK — из приглашения; Endpoint, AllowedIPs, адрес — из стоящего: документ мог их сменить."""
    switched(w.st, w.p)
    assert len(w.scene.switches) == 1
    k = w.scene.switched_keys()[0]
    assert (k.priv, k.srv, k.psk) == (K_NEW, SRV_NEW, PSK_NEW), "встали не новые ключи"
    assert (k.endpoint, k.allowed, k.address) == (ENDPOINT, ALLOWED, ADDR), "Endpoint/AllowedIPs откатились к приглашению"
    assert w.scene.switches[0][1] is False, "обычная смена ключей названа сопряжением"
    rk = w.p.api.state()
    assert rk.phase == "switched" and w.p.api.busy() is True
    assert w.scene.issued == [], "метка выпуска поднята до решения сервера"


def test_the_switch_reconnects_the_channel_and_leaves_its_hold_alone(w):
    """Сессия на прежних ключах закрывается, новая — сразу: фиксация ждёт приветствия новым ключом. Остановку
    подключений смена ключей не трогает (иначе снимала бы её после отказа в сопряжении)."""
    switched(w.st, w.p)
    assert len(w.scene.channel.calls_of("reconnect")) == 1, "сессия на прежних ключах не закрыта"
    assert w.scene.channel.calls_of("hold") == []


def test_link_go_without_an_invitation_or_for_another_number_touches_nothing(w):
    _go(w)
    assert w.scene.acks()[-1][:2] == (RID, "declined") and w.scene.switches == []
    w.p.word("link_next", next_word())
    _go(w, "ffffffffffff")
    assert w.scene.acks("ffffffffffff")[-1][1] == "declined"
    assert w.scene.switches == [] and w.p.api.state().phase == "ready"
    assert _events(w) == [], "устаревший link_go потревожил человека"


def test_a_busy_host_repeats_the_switch_step_instead_of_failing_it(w):
    """`busy{applying}` — служба хоста занята, ничего не тронуто: шаг повторяется, переход не срывается."""
    invited(w.p)
    w.scene.outcomes = ["busy"]
    _go(w)
    for _ in range(3):
        if len(w.scene.switches) >= 2:
            break
        w.st.clock.shift(seconds=rekey_model.TICK_S)
        w.p.tick()
    assert len(w.scene.switches) >= 2, "шаг переключения не повторён после «занято»"
    assert {k.priv for k in w.scene.switched_keys()} == {K_NEW}, "повтор ставил не новые ключи"
    assert w.p.api.state().phase == "switched" and keys_of(w.scene.live).priv == K_NEW, "переход сорван отказом «занято»"
    assert [a for a in w.scene.acks() if a[1] == "declined"] == [] and FAILED not in _events(w)


def test_a_refused_switch_leaves_the_old_link_and_the_same_number_stays_refused(w):
    invited(w.p)
    w.scene.outcomes = ["failed"]
    _go(w)
    assert w.scene.live == STANDING
    state, why = w.scene.acks()[-1][1:]
    assert state == "declined" and why in ("link_down", "host", "conf"), "сервер не узнал, что ключи не встали"
    assert _events(w) == [FAILED], "человек не узнал, что ключи не встали"
    w.p.word("link_next", next_word())
    assert w.scene.acks()[-1][:2] == (RID, "declined") and len(w.scene.switches) == 1


def test_no_server_answer_within_the_switch_term_goes_back_once(w):
    switched(w.st, w.p)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S - 5)
    w.p.tick()
    assert w.p.api.state().phase == "switched" and len(w.scene.switches) == 1
    w.st.clock.shift(seconds=10)
    w.p.tick()
    back = w.scene.switched_keys()[-1]
    assert (back.priv, back.srv, back.psk) == (K_OLD, SRV_OLD, PSK_OLD), "прежний конфиг не вернулся"
    assert w.p.api.state().phase == "back" and w.p.api.busy() is True
    w.p.tick()
    w.st.clock.shift(seconds=rekey_model.TICK_S)
    w.p.tick()
    assert _events(w) == [FAILED], "«вернул прежние» сказано не один раз"


def test_a_busy_host_on_the_way_back_repeats_and_still_tells_once(w):
    switched(w.st, w.p)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.scene.outcomes = ["busy"]
    for _ in range(4):
        w.p.tick()
        w.st.clock.shift(seconds=rekey_model.TICK_S)
    assert w.scene.switched_keys()[-1].priv == K_OLD, "возврат брошен после «занято»"
    assert _events(w) == [FAILED]


def test_the_tick_skips_while_a_switch_is_in_flight(w):
    """Идёт `link_go` (замок перехода у другого потока) — такт ничего не решает: иначе вернул бы прежние посреди
    переключения и сказал бы «вернул» дважды."""
    invited(w.p)
    inside, release = threading.Event(), threading.Event()

    def hold(_text):
        inside.set()
        assert release.wait(10), "тест не отпустил переключение"
    w.scene.on_switch = hold
    t = threading.Thread(target=_go, args=(w,))
    t.start()
    try:
        assert inside.wait(10), "link_go не дошёл до службы хоста"
        w.st.clock.shift(seconds=rekey_model.SWITCH_S + 30)
        w.p.tick()
        assert len(w.scene.switches) == 1 and _events(w) == [], "такт решал посреди переключения"
    finally:
        w.scene.on_switch = None
        release.set()
        t.join(10)
    assert not t.is_alive()


def test_the_first_server_word_on_the_new_keys_fixes_them_once(w):
    switched(w.st, w.p)
    w.p.part.opened(SERVER)
    assert w.scene.said("link_done") == [{"id": RID, "ok": True, "keys": "new"}]
    assert _events(w) == [SWITCHED]
    assert w.scene.issued == [w.st.clock.moment()], "метка выпуска не поднята после смены ключей"
    assert w.p.api.state() is None and w.p.api.busy() is False
    w.p.part.opened(SERVER)
    assert len(w.scene.said("link_done")) == 1 and _events(w) == [SWITCHED], "итог повторился на следующей сессии"


def test_the_standing_config_not_the_record_decides_which_keys_are_fixed(w):
    """Запись говорит «переключились», а стоит прежний конфиг: «✅ новые» было бы ложью, а `keys new` увёл бы
    сервер на ключи, которых у шлюза нет."""
    switched(w.st, w.p)
    w.scene.live = STANDING
    w.p.part.opened(SERVER)
    assert w.scene.said("link_done") == [{"id": RID, "ok": False, "keys": "old"}]
    assert SWITCHED not in _events(w)


def test_a_server_answer_after_going_back_names_the_old_keys_silently(w):
    _back(w)
    w.p.part.opened(SERVER)
    assert w.scene.said("link_done") == [{"id": RID, "ok": False, "keys": "old"}]
    assert _events(w) == [FAILED], "о возврате человек уже знает — второе сообщение лишнее"
    assert w.p.api.state() is None


def test_a_server_word_without_a_switch_fixes_nothing(w):
    w.p.part.opened(SERVER)
    w.p.word("link_next", next_word())
    w.p.part.opened(SERVER)
    assert w.scene.said("link_done") == [] and w.p.api.state().phase == "ready"


def test_the_search_doubles_its_step_up_to_half_an_hour(w):
    """Линк молчит на обоих конфигах: второй — через 3 минуты, шаг удваивается до 30 минут, конфиги чередуются."""
    _back(w)
    w.scene.alive = False
    tries = ticks(w.st, w.p, w.scene, 3 * 3600)
    start = rekey_model.SWITCH_S + 5
    gaps = [b - a for a, b in zip([float(start)] + tries, tries)]
    want = [180, 360, 720, 1440, 1800, 1800]
    assert len(gaps) >= len(want), gaps
    for got, exp in zip(gaps, want):
        assert exp <= got <= exp + 70, f"шаги поиска {gaps}, ждали {want}…"
    names = [k.priv for k in w.scene.switched_keys()[2:6]]
    assert names == [K_NEW, K_OLD, K_NEW, K_OLD], "поиск не чередует два конфига"


def test_a_single_dead_reading_does_not_move_the_link(w):
    _back(w)
    w.st.clock.shift(seconds=rekey_model.SEARCH_STEP_S[0] + 5)
    w.scene.alive = False
    w.p.tick()
    w.scene.alive = True
    ticks(w.st, w.p, w.scene, 600)
    assert len(w.scene.switches) == 2, "линк переставлен по одному замеру"


def test_the_search_reads_the_live_handshake_at_its_step(w):
    """Поиск меряет рукопожатие живьём, а не по фактам такта монитора (минута на замер), и не чаще шага замера."""
    _back(w)
    before = len(w.scene.gwhost.calls_of("link_peer"))
    ticks(w.st, w.p, w.scene, 120)
    reads = len(w.scene.gwhost.calls_of("link_peer")) - before
    assert 120 // rekey_model.DEAD_STEP_S - 1 <= reads <= 120 // rekey_model.DEAD_STEP_S + 1, reads
    assert w.scene.gwhost.calls_of("link") == [], "поиск судит по фактам такта монитора"


def test_two_dead_readings_in_a_row_are_needed_and_not_closer_than_the_step(w):
    _back(w)
    w.st.clock.shift(seconds=rekey_model.SEARCH_STEP_S[0] + 5)
    w.scene.alive = False
    w.p.tick()                                   # первый «мёртвый» замер
    w.st.clock.shift(seconds=rekey_model.TICK_S)
    w.p.tick()                                   # раньше шага замера — не замер
    assert len(w.scene.switches) == 2, "линк переставлен вторым замером ближе шага"
    w.st.clock.shift(seconds=rekey_model.DEAD_STEP_S)
    w.p.tick()
    assert len(w.scene.switches) == 3 and w.scene.switched_keys()[-1].priv == K_NEW


def _peer(w, *, ago: int, alive: bool) -> None:
    """Пир линка с рукопожатием `ago` секунд назад и суждением `gw.host` «жив ли» — порознь."""
    when = w.st.clock.clock.moment(w.st.clock.now() - timedelta(seconds=ago))
    w.scene.gwhost.reset("link_peer").answer_with(
        "link_peer", lambda: LinkPeer(pub=SRV_OLD, addr="203.0.113.10", port=51820, handshake=when, alive=alive))  # type: ignore[arg-type]


def test_the_search_takes_the_verdict_of_the_host_not_its_own_threshold(w):
    """Порог «линк жив» — у `gw.host` (`LinkPeer.alive`, его настройка): свежее по часам рукопожатие, а `gw.host`
    сказал «мёртв», — мёртв; своей копии порога у поиска нет."""
    _back(w)
    w.st.clock.shift(seconds=rekey_model.SEARCH_STEP_S[0] + 5)
    _peer(w, ago=5, alive=False)
    w.p.tick()
    w.st.clock.shift(seconds=rekey_model.DEAD_STEP_S)
    w.p.tick()
    assert len(w.scene.switches) == 3, "суждение gw.host «мёртв» поиск не принял"


def test_an_old_handshake_the_host_calls_alive_moves_nothing(w):
    _back(w)
    _peer(w, ago=100_000, alive=True)
    ticks(w.st, w.p, w.scene, 2 * rekey_model.SEARCH_STEP_S[0], step=rekey_model.DEAD_STEP_S)
    assert len(w.scene.switches) == 2, "живой по суждению gw.host линк переставлен по своему порогу"


def test_an_unknown_link_decides_nothing(w):
    """Такт монитора не узнал линк — «не знаю», а не «мёртв»: поиск линк не трогает."""
    _back(w)
    w.scene.unknown = True
    ticks(w.st, w.p, w.scene, 3 * 3600, step=60)
    assert len(w.scene.switches) == 2


def test_the_search_stops_moving_once_the_link_is_alive(w):
    _back(w)
    w.scene.alive = False
    while len(w.scene.switches) < 3 and w.st.clock.monotonic() < 3600:
        ticks(w.st, w.p, w.scene, 60)
    assert w.scene.switched_keys()[-1].priv == K_NEW, "поиск не дошёл до нового конфига"
    w.scene.alive = True
    ticks(w.st, w.p, w.scene, 6 * 3600, step=120)
    assert len(w.scene.switches) == 3, "живой линк переставляли"


def test_the_found_new_keys_are_fixed_by_the_server_word(w):
    _back(w)
    w.scene.alive = False
    while len(w.scene.switches) < 3 and w.st.clock.monotonic() < 3600:
        ticks(w.st, w.p, w.scene, 60)
    w.scene.alive = True
    w.p.part.opened(SERVER)
    assert w.scene.said("link_done") == [{"id": RID, "ok": True, "keys": "new"}]
    assert _events(w) == [FAILED, SWITCHED]


def test_after_a_day_on_a_live_link_the_search_ends(w):
    _back(w)
    w.st.clock.shift(seconds=rekey_model.SEARCH_S + 60)
    w.p.tick()
    w.p.tick()
    assert w.p.api.state() is None and w.p.api.busy() is False, "поиск на живом линке не закрылся через сутки"
    ticks(w.st, w.p, w.scene, 3600, step=60)
    assert len(w.scene.switches) == 2


def test_after_a_day_a_dead_link_is_still_searched(w):
    """Закрыться на мёртвом линке — оставить шлюз на случайном из двух конфигов навсегда."""
    _back(w)
    w.scene.alive = False
    w.st.clock.shift(seconds=rekey_model.SEARCH_S - 30)
    w.p.tick()
    tries = ticks(w.st, w.p, w.scene, 3 * 3600, step=60)
    assert w.p.api.state().phase == "back" and len(tries) >= 2, f"поиск после суток остановился: {tries}"
    gaps = [b - a for a, b in zip(tries, tries[1:])]
    assert max(gaps) <= rekey_model.SEARCH_STEP_S[1] + 120, gaps


def test_consent_never_searches_even_on_a_dead_link(w):
    """Из «готов» поиска нет: сервер на новых ключах бывает только после `link_go`; поиск отсюда увёл бы шлюз на
    ключи, которых у сервера нет."""
    invited(w.p)
    w.scene.alive = False
    ticks(w.st, w.p, w.scene, 6 * 3600, step=60)
    assert w.scene.switches == [] and w.p.api.state().phase == "ready"


def test_nothing_secret_goes_into_the_events(w):
    switched(w.st, w.p)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.p.tick()
    text = repr([(e.kind, e.variant, dict(e.fields)) for e in w.st.events.emitted])
    for secret in (K_NEW, K_OLD, PSK_NEW, PSK_OLD, NEW, STANDING):
        assert secret not in text, "ключ линка попал в событие"
