"""Жизнь сессии канала со стороны шлюза: куда и с чем подключается, приветствие и нонсы, порядок вызовов частей,
закрытие, переподключение с паузами, «линк ожил — сразу», конфиг линка пропал — клиент гасится.

Цена ошибки: шлюз стучится не туда или не с тем ключом — сервер его не слышит, документ и ответы не ходят; части
получают слова до `opened` или после `closed` (ответ уходит в мёртвую сессию); ровный ритм попыток — маячок на
линке; после снятия обвязки шлюз до конца процесса стучится в несуществующий линк.
"""
from __future__ import annotations

import time

from awgbot.agent.gw.channel.model import SESSION_PAUSES_S, Server, State
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.proto.release import LINE, VERSION

from ._make import CONF, LINK_ADDR, MARK, SERVER_ADDR, offline_state, wait


SETTLE_S = 0.2                                   # уступка потоку сессии перед сдвигом часов


# ── куда и с чем ─────────────────────────────────────────────────────────────

def test_the_gateway_dials_the_server_address_of_its_link_on_the_default_port(ch):
    ch.accept()
    assert ch.net.dials[0][:2] == (SERVER_ADDR, wlink.DEFAULT_PORT), ch.net.dials
    assert SERVER_ADDR == wlink.link_hosts(LINK_ADDR)[0]


def test_the_port_comes_from_the_plumbing_unit(ch):
    ch.scene.port = 8799
    ch.accept()
    assert ch.net.dials[0][1] == 8799, ch.net.dials


def test_a_part_with_its_own_port_takes_the_session_there(ch):
    """Сессия сопряжения идёт на порт из токена — его называет часть (`Part.port`)."""
    ch.scene.part("gw.join", ["join_eph", "join_ok"], port=9123)
    ch.accept()
    assert ch.net.dials[0][1] == 9123, ch.net.dials


def test_the_hello_is_unsigned_by_nonce_and_names_the_release_the_line_and_the_nonce(ch):
    srv = ch.accept()
    hello = srv.hello()
    assert srv.first.kind == "hello" and srv.first.version == VERSION and srv.first.line == LINE
    assert hello.body["proto"] == envelope.PROTO
    assert len(srv.gw_nonce) == envelope.NONCE_BYTES


def test_the_hello_carries_the_fields_of_the_parts(ch):
    ch.scene.part("gw.lan", ["lists"], hello={"lists_hash": "ab" * 32})
    ch.scene.part("gw.keep", ["keep_ok"], hello={"keep_hash": "0123456789abcdef", "keep_new": False,
                                                 "keep_fresh": True})
    srv = ch.accept()
    body = srv.hello().body
    assert body["lists_hash"] == "ab" * 32
    assert (body["keep_hash"], body["keep_new"], body["keep_fresh"]) == ("0123456789abcdef", False, True)


def test_every_session_has_its_own_gateway_nonce(ch):
    """Повтор записанной сессии отсекают нонсы: один нонс на две сессии — запись прошлой примет сервер."""
    srv = ch.open()
    first = srv.gw_nonce
    srv.peer.close()
    ch.redial()
    srv2 = ch.accept()
    srv2.hello()
    assert srv2.gw_nonce != first


def test_the_words_after_the_role_are_signed_with_the_server_nonce_and_numbered_up(ch):
    srv = ch.open()
    hello_seq = srv.hello_raw["seq"]
    ch.api.send("claim", {"token": _claim()})
    ch.api.send(MARK, {})
    seqs = []
    while True:
        line = srv.peer.line()
        raw = envelope.unpack(srv.key, line, nonce=srv.nonce)      # подпись нонсом сервера, иначе — отказ
        seqs.append(raw["seq"])
        if raw["t"] == MARK:
            break
    assert seqs == sorted(set(seqs)) and seqs[0] > hello_seq, (hello_seq, seqs)


# ── состояние и части ────────────────────────────────────────────────────────

def test_before_any_session_the_state_is_offline_and_the_server_unknown(ch):
    assert ch.api.state() == offline_state()
    assert ch.api.server() == Server(role=None, carries=False, standby=None, slot_name="", version=None, bot="",
                                     bot_name="", lan_virtual=())


def test_an_open_session_is_online_since_the_role(ch):
    ch.open()
    at = ch.clock.moment()
    st = ch.api.state()
    assert st == State(online=True, since=at, joining=False, need=None, need_here=False), st


def test_the_parts_get_opened_in_order_with_the_server_before_any_word(ch):
    for name in ("gw.lan", "gw.own", "gw.cfg"):
        ch.scene.part(name, {"gw.lan": ["lists"], "gw.own": ["own_set"], "gw.cfg": ["cfg"]}[name])
    srv = ch.open(name="gw-one")
    srv.say("cfg", _cfg_body())
    assert wait(lambda: ch.scene.words("gw.cfg")), "слово не дошло до части"
    opened = ch.scene.entries("opened")
    assert [e[1] for e in opened] == ["gw.lan", "gw.own", "gw.cfg"], opened
    assert all(e[2].slot_name == "gw-one" and e[2].version == VERSION for e in opened)
    kinds = [e[0] for e in ch.scene.entries()]
    assert kinds.index("word") > max(i for i, k in enumerate(kinds) if k == "opened")


def test_the_first_signed_word_of_a_session_confirms_the_new_process_once(ch):
    """Подпись сервера доказывает, что линк и ключ живы: сторож обновления не откатывает новый выпуск."""
    srv = ch.open()
    srv.say("ask", {"what": "snap"})
    ch.mark()
    assert ch.scene.updates.calls_of("alive") == [{"reason": "channel"}], ch.scene.updates.calls_of("alive")


def test_the_server_closing_ends_the_session_and_every_part_hears_closed(ch):
    ch.scene.part("gw.lan", ["lists"])
    ch.scene.part("gw.cfg", ["cfg"])
    srv = ch.open()
    srv.peer.close()
    assert wait(lambda: not ch.api.state().online), "сессия жива после закрытия сервером"
    assert wait(lambda: len(ch.scene.entries("closed")) == 2)
    assert [e[1] for e in ch.scene.entries("closed")] == ["gw.lan", "gw.cfg"]
    assert ch.api.state().since is None


def test_the_process_stop_closes_the_connection(ch):
    srv = ch.open()
    assert ch.runner.halt(), "долгая задача не остановилась"
    assert srv.peer.wait_closed(1.0), "соединение пережило остановку процесса"


def test_a_session_after_the_break_opens_the_parts_again(ch):
    ch.scene.part("gw.cfg", ["cfg"])
    srv = ch.open()
    srv.peer.close()
    assert wait(lambda: ch.scene.entries("closed"))
    ch.redial()
    ch.open()
    assert [e[0] for e in ch.scene.entries() if e[0] in ("opened", "closed")] == ["opened", "closed", "opened"]


def test_a_silent_server_is_given_up_and_redialled(ch):
    """Сервер принял соединение и молчит: шлюз не висит вечно — срок первой строки по его часам."""
    srv = ch.accept()
    srv.hello()
    assert wait(srv.peer.idle)
    ch.advance(envelope.FIRST_LINE_S + 1)
    assert srv.peer.wait_closed(), "шлюз ждёт первого слова сервера без срока"
    assert ch.api.state().online is False


# ── переподключение ──────────────────────────────────────────────────────────

def test_reconnect_pauses_grow_and_stay_at_five_minutes_with_a_shift_within_thirty_percent(ch):
    """Каждая пауза — не раньше 70 % своей ступени и не позже 130 %; после верхней ступени — она же.

    Пауза считается от момента, когда поток сессии получил отказ; поток ставит срок сразу после отказа, но часы
    теста не должны сдвинуться раньше — поэтому перед сдвигом короткая уступка потоку (`SETTLE_S`; срок паузы
    тело считает по подставным часам, настоящее время здесь не мера, а только очередь потоков)."""
    ch.net.refuse(100)
    ch.run()
    assert ch.net.wait_dials(1)
    for step, pause in enumerate(SESSION_PAUSES_S + (300, 300)):
        n = ch.net.count()
        time.sleep(SETTLE_S)
        ch.advance(pause * 0.69)
        assert not ch.net.wait_dials(n + 1, 0.3), f"ступень {step}: набор раньше 70 % паузы {pause} с"
        ch.advance(pause * 0.62)
        assert ch.net.wait_dials(n + 1), f"ступень {step}: набора нет и после 130 % паузы {pause} с"


def test_a_link_that_came_back_redials_at_once_without_waiting_for_the_pause(ch):
    """Линк ожил (коммит `gw.host`), а сессии нет — такт `watch` переподключает сразу."""
    ch.net.refuse(1)
    ch.run()
    assert ch.net.wait_dials(1)
    st = ch.st
    st.commit_of("gw.host")
    assert "gw.channel.watch" in st.sched.woken(), st.sched.woken()
    st.sched.run_woken()
    assert ch.net.wait_dials(2), "живой линк ждёт паузы переподключения"


def test_a_steady_link_with_a_session_never_redials(ch):
    ch.open()
    st = ch.st
    for _ in range(3):
        st.commit_of("gw.host")
        st.sched.run_woken()
    ch.mark()
    assert ch.net.count() == 1, ch.net.dials


def test_the_watch_tick_wakes_on_the_plumbing_module_only(ch):
    st = ch.st
    st.commit_of("updates")
    assert "gw.channel.watch" not in st.sched.woken()
    st.commit_of("gw.host")
    assert "gw.channel.watch" in st.sched.woken()


# ── конфиг линка пропал ──────────────────────────────────────────────────────

def test_a_link_conf_gone_for_a_moment_keeps_the_session(ch):
    """Перезапись конфига — мгновение: живую сессию такт гасить не должен."""
    srv = ch.open()
    ch.scene.conf = None
    ch.st.tick("gw.channel.watch")
    ch.advance(599)
    ch.st.tick("gw.channel.watch")
    ch.scene.conf = CONF
    ch.advance(10)
    ch.st.tick("gw.channel.watch")
    assert not srv.peer.closed, "мгновенная пропажа конфига погасила сессию"
    assert ch.api.state().online


def test_a_link_conf_gone_for_longer_than_ten_minutes_retires_the_client(ch):
    srv = ch.open()
    ch.scene.conf = None
    ch.st.tick("gw.channel.watch")
    ch.advance(599)
    ch.st.tick("gw.channel.watch")
    assert not srv.peer.closed, "клиент погашен раньше срока"
    ch.advance(2)
    ch.st.tick("gw.channel.watch")
    assert srv.peer.wait_closed(), "клиент жив без конфига линка дольше срока"
    n = ch.net.count()
    ch.scene.conf = CONF                         # даже если конфиг вернулся — до конца процесса
    for _ in range(4):
        ch.advance(400)
        ch.st.tick("gw.channel.watch")
    assert not ch.net.wait_dials(n + 1, 0.5), "погашенный клиент снова стучится"
    assert ch.api.state().online is False


def _cfg_body():
    from tests5.wire.gwchan import _make as words
    return words.body("cfg")


def _claim():
    from tests5.wire.gwchan import _make as words
    return words.body("claim")["token"]


def test_the_channel_emits_no_events_and_no_signals(ch):
    """События шлюза серверу не идут, а у канала своих событий нет вовсе."""
    ch.scene.part("gw.cfg", ["cfg"])
    srv = ch.open()
    srv.say("cfg", _cfg_body())
    assert wait(lambda: ch.scene.words())
    srv.peer.close()
    assert wait(lambda: not ch.api.state().online)
    assert ch.st.events.emitted == [] and ch.st.events.signalled == [], ch.st.events.kinds()
