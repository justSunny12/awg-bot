"""Сессия канала конфигурации (`slots.md` I.2, I.4, I.6; II.11 п. 15–18; II.9 `slots.channel`): шлюз подключается к
слушателю на адресе своего линка, сервер сверяет ключ канала, нонс, порядок `seq`; первое слово сервера; что
закрывает сессию и что сессия переживает; вторая сессия слота вытесняет первую; верхние модули слышат открытие,
слова своего семейства и закрытие (`Rider`).

Соединение — транспорт канала в памяти общего стенда (`tests5/slots/_pipe.py`); срок первого слова идёт по
подставным часам стенда.

Цена ошибки: сервер отвечает на строку, подписанную не тем ключом, — посторонний на линке узнаёт выпуск сервера и
держит сессию; повтор записанной строки проходит в новой сессии — документ и смена ключей применяются второй раз;
сессия рвётся на незнакомом слове более нового выпуска той же линии — шлюз переподключается без конца; вторая
сессия не вытесняет зависшую первую — шлюз после перезагрузки не получает ни документа, ни роли; шлюз, у которого
часы ушли на сутки, теряет канал (часы в проверку не входят), а расхождение в пять минут карточка не показывает.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.wire import envelope
from awgbot.proto.release import LINE, VERSION
from tests5.kit import FakeClock
from tests5.kit.clock import T0
from tests5.slots._make import Gw, key
from tests5.wire.gwchan import _make as words

from ._make import FAULT_BAD_NONCE, alive_word, again, fault, raw_word, until


def _snapped(w, n=1):
    return until(lambda: w.slots.snapshot(n) is not None)


# ── открытие ─────────────────────────────────────────────────────────────────

def test_the_first_server_word_is_the_role_signed_with_the_gateway_nonce(w):
    """До `hello` сервер молчит: первое, что приходит в соединение, — `role` с выпуском и линией сервера и его
    нонсом, подписанный нонсом шлюза (`Gw.take` проверяет подпись и `seq`)."""
    gw = w.usable_slot(1)
    w.listen()
    conn = w.connect(1)
    first = conn.open()
    assert [m.kind for m in conn.got] == ["role"], "первым словом сервера пришла не роль"
    assert (first.body["server"], first.body["line"]) == (VERSION, LINE)
    assert len(gw.server_nonce) == envelope.NONCE_BYTES and gw.server_nonce != gw.nonce


def test_every_session_gets_its_own_server_nonce(w):
    gw = w.usable_slot(1)
    w.listen()
    a, _ = w.session(1)
    a.close()
    assert until(lambda: not w.slots.channel_alive(1)), "сессия не закрылась вслед за шлюзом"
    gw2 = again(gw)
    w.session(1, gw2)
    assert gw2.server_nonce != gw.server_nonce, "нонс сервера повторился в новой сессии — повтор строк проходит"


@pytest.mark.parametrize("active, flag", [(1, True), (None, False), (2, False)])
def test_the_role_says_whether_the_slot_carries_the_traffic(w, active, flag):
    """`role.active` — со слов маршрутизации (порт `Traffic.active`) в момент сессии."""
    w.usable_slot(1)
    w.up.set("traffic.active", active)
    w.listen()
    _, role = w.session(1)
    assert role.body["active"] is flag


@pytest.mark.parametrize("on", [True, False])
def test_the_role_names_the_server_bot_only_when_it_is_up(w, on):
    """`role.adapters` — бот сервера (`channels.telegram.adapter`); не поднят — пусто."""
    w.usable_slot(1)
    w.low.adapter = Adapter(on=on, number=1111111111, handle="srv_one_bot", name="Srv one")
    w.listen()
    _, role = w.session(1)
    want = [{"p": "telegram", "handle": "srv_one_bot", "name": "Srv one"}] if on else []
    assert role.body["adapters"] == want


def test_a_tick_before_hello_does_not_spoil_the_first_word(w):
    """Такт живости между соединением и `hello` ничего не шлёт в соединение без сессии."""
    w.usable_slot(1)
    w.listen()
    conn = w.connect(1)
    w.tick("slots.liveness")
    conn.open()
    assert conn.got[0].kind == "role"


# ── ключ канала ──────────────────────────────────────────────────────────────

def test_a_hello_signed_by_another_key_gets_not_a_byte_and_is_no_contact(w):
    w.usable_slot(1)
    w.listen()
    stranger = Gw(1, w.clock, priv=key(0x99))
    conn = w.connect(1, stranger)
    conn.hello()
    assert conn.rest() == b"", "сервер ответил строке, подписанной не ключом канала слота"
    assert until(lambda: fault(w, 1) == "signature"), fault(w, 1)
    ch = w.slots.channel(1)
    assert (ch.ever, ch.seen_at) == (False, None), "отвергнутое соединение засчитано как связь со шлюзом"
    assert w.slots.get(1).usable is True and ch.other is None, "порча подписи сделала слот «голой карточкой»"


def test_the_channel_key_is_read_anew_for_every_session(w):
    """После замены машины в слоте номер тот же, ключ новый: слушатель берёт ключ из линка на каждую сессию."""
    old = w.usable_slot(1)
    w.listen()
    a, _ = w.session(1)
    a.close()
    assert until(lambda: not w.slots.channel_alive(1))
    new = Gw(1, w.clock, priv=key(0x77))
    w.gws[1] = new                                     # `link.slot_side` теперь отдаёт ключ новой машины
    stale = w.connect(1, again(old))
    stale.hello()
    assert stale.rest() == b"", "прежний ключ слота всё ещё открывает сессию"
    w.session(1, new)


def test_a_rejected_newcomer_does_not_displace_the_live_session(w):
    gw = w.usable_slot(1)
    w.listen()
    live, _ = w.session(1)
    intruder = w.connect(1, Gw(1, w.clock, priv=key(0x99)))
    intruder.hello()
    assert intruder.rest() == b""
    assert alive_word(w, live, gw), "живую сессию сбил посторонний с чужим ключом"
    assert w.slots.channel_alive(1)


def test_the_second_session_of_a_slot_displaces_the_first(w):
    """Вытеснение отказа не пишет (как в 4.2.0): у слота живая сессия, «последний отказ» ей не про что."""
    gw = w.usable_slot(1)
    w.listen()
    first, _ = w.session(1)
    gw2 = again(gw)
    second, _ = w.session(1, gw2)
    assert first.closed(), "первая сессия слота осталась жить рядом со второй"
    assert fault(w, 1) is None, fault(w, 1)
    assert alive_word(w, second, gw2), "вторая сессия не принимает слов"
    opened = [a["slot"] for a in w.trail.of("rider.upd.opened")]
    assert opened == [1, 1], "верхние не услышали открытия второй сессии"
    assert w.trail.of("rider.upd.closed") == [], "вытесненная сессия дала закрытие, хотя за ней сразу новая"


# ── нонс и порядок ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("nonce", [None, "!!не-нонс!!"])
def test_a_hello_without_a_proper_nonce_ends_the_session_and_is_not_a_foreign_form(w, nonce):
    """Постоянная часть формы 5.x на месте (выпуск, линия) — это не чужая форма: обязательное поле первого слова
    не по форме — разрыв с отказом, слот пригоден."""
    gw = w.usable_slot(1)
    w.listen()
    body = gw.hello_body()
    if nonce is None:
        body.pop("nonce")
    else:
        body["nonce"] = nonce
    conn = w.connect(1)
    conn.hello(gw.hello_raw(body))
    assert conn.rest() == b""
    assert until(lambda: fault(w, 1) == FAULT_BAD_NONCE), fault(w, 1)
    assert w.slots.get(1).usable is True and w.slots.channel(1).other is None
    assert w.events("slots").kinds() == []


def test_a_word_signed_without_the_server_nonce_ends_the_session(w):
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.send(raw_word(gw, "snap", words.body("snap"), nonce=gw.nonce))
    assert conn.closed()
    assert until(lambda: fault(w, 1) == "signature"), fault(w, 1)
    assert w.slots.snapshot(1) is None, "слово, подписанное не нонсом сервера, принято"


def test_a_replayed_seq_ends_the_session(w):
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    assert alive_word(w, conn, gw)
    conn.send(raw_word(gw, "upd_ack", words.body("upd_ack"), seq=gw.seq))
    assert conn.closed()
    assert until(lambda: fault(w, 1) == "replay"), fault(w, 1)
    assert len(w.trail.of("rider.upd.word")) == 1, "повтор строки дошёл до верхнего модуля"


def test_a_line_of_a_past_session_does_not_pass_in_the_next_one(w):
    """Записавший сессию повторяет её `hello` (сессия откроется — у неё новый нонс сервера) и следующую строку:
    строка подписана нонсом прошлой сессии и не проходит."""
    gw = w.usable_slot(1)
    w.listen()
    a = w.connect(1)
    hello = gw.hello()
    a.hello(hello)
    a.take()
    recorded = gw.snap()
    a.close()
    assert until(lambda: not w.slots.channel_alive(1))
    b = w.connect(1, again(gw))
    b.hello(hello)
    b.take("role")
    b.send(recorded)
    assert b.closed()
    assert until(lambda: fault(w, 1) == "signature"), fault(w, 1)
    assert w.slots.snapshot(1) is None, "строка прошлой сессии принята в новой"


# ── часы ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("off, want", [
    (timedelta(days=1), 86400), (timedelta(minutes=5), 300), (-timedelta(minutes=5), 300),
    (timedelta(minutes=1), None)])
def test_the_gateway_clock_is_not_checked_and_its_skew_shows_from_two_minutes(w, off, want):
    gw = w.usable_slot(1)
    w.listen()
    off_gw = Gw(1, FakeClock(T0 + off), priv=gw.priv)
    conn, _ = w.session(1, off_gw)
    conn.send(off_gw.snap())                           # расхождение — `ts` снимка против момента приёма (как 4.2.0)
    assert _snapped(w)
    skew = w.slots.channel(1).clock_skew
    if want is None:
        assert skew is None, f"расхождение меньше двух минут показано: {skew}"
    else:
        assert skew is not None and abs(skew - want) <= 5, f"расхождение часов {skew}, ждали ≈ {want}"


# ── что сессия переживает и что её закрывает ─────────────────────────────────

def test_an_overlong_line_ends_the_session_unparsed(w):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.send(b"A" * (envelope.MAX_LINE + 100) + b"\n")
    assert conn.closed()
    assert until(lambda: fault(w, 1) == "too_long"), fault(w, 1)


def test_a_line_that_is_not_an_envelope_ends_the_session(w):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.send(b"hello there\n")
    assert conn.closed()
    assert until(lambda: fault(w, 1) == "not_message"), fault(w, 1)


def test_an_unknown_kind_is_skipped_and_the_session_lives(w):
    """Вид более нового выпуска той же линии — пропускается (строка журнала), сессия цела."""
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.send(raw_word(gw, "zz_later", {"x": 1}))
    assert alive_word(w, conn, gw), "сессия не пережила незнакомого вида"
    assert w.slots.channel_alive(1)


def test_a_word_of_the_server_side_from_the_gateway_is_skipped_and_the_session_lives(w):
    """Шлюз прислал вид, который шлёт только сервер (`role`): пропуск, как незнакомый вид (как в 4.2.0)."""
    gw = w.usable_slot(1)
    w.listen()
    conn, role = w.session(1)
    conn.send(raw_word(gw, "role", dict(role.body)))
    assert alive_word(w, conn, gw), "слово чужой стороны сорвало сессию"
    assert w.trail.of("rider.upd.word")[0]["msg"].kind == "upd_ack"


def test_words_in_a_row_are_not_limited_by_rate(w):
    """Предела частоты слов в сессии нет (как в 4.2.0): сессию держит ключ канала, повтор отсекает `seq`."""
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    for _ in range(50):
        conn.send(gw.word("upd_ack", words.body("upd_ack")))
    assert until(lambda: len(w.trail.of("rider.upd.word")) == 50), len(w.trail.of("rider.upd.word"))
    assert w.slots.channel_alive(1)


# ── срок первого слова ───────────────────────────────────────────────────────

def test_no_first_word_in_time_closes_the_connection_with_hello_timeout(w):
    """Соединение без первого слова закрывается по сроку монотонных часов сборки; до срока — ждёт."""
    from awgbot.agent.slots.channel.server import FIRST_LINE_S
    w.usable_slot(1)
    w.listen()
    conn = w.connect(1)
    assert until(conn.end.idle), "слушатель не принял соединение"
    w.clock.shift(seconds=FIRST_LINE_S - 1)
    assert not conn.end.closed, "соединение закрыто раньше срока первого слова"
    w.clock.shift(seconds=2)
    assert conn.rest() == b"", "соединению без первого слова что-то написано"
    assert until(lambda: fault(w, 1) == "hello_timeout"), fault(w, 1)


def test_a_silent_newcomer_leaves_the_live_session_and_its_fault_alone(w):
    """Пустое соединение с адреса шлюза при живой сессии: по сроку закрыто, живая сессия цела, отказа нет."""
    from awgbot.agent.slots.channel.server import FIRST_LINE_S
    gw = w.usable_slot(1)
    w.listen()
    live, _ = w.session(1)
    silent = w.connect(1)
    assert until(silent.end.idle), "слушатель не принял соединение"
    w.clock.shift(seconds=FIRST_LINE_S + 1)
    assert silent.rest() == b""
    assert fault(w, 1) is None, fault(w, 1)
    assert alive_word(w, live, gw), "пустое соединение сбило живую сессию"


def test_silent_connections_of_one_slot_do_not_shut_the_door_for_another(w):
    """Шлюз одного слота открывает соединения и молчит: его ожидающих — не больше предела на линк, и шлюз другого
    слота в это время открывает сессию (отказ одного слота не становится отказом всех)."""
    from awgbot.agent.slots.channel.server import PENDING_MAX, PENDING_PER_LINK
    w.usable_slot(1)
    gw2 = w.usable_slot(2)
    w.listen()
    silent = [w.connect(1) for _ in range(PENDING_MAX + 2)]
    assert until(lambda: sum(1 for c in silent if c.end.closed) >= len(silent) - PENDING_PER_LINK), \
        "молчащие соединения одного слота держатся сверх предела на линк"
    live, _ = w.session(2)
    assert alive_word(w, live, gw2), "шлюз второго слота не открыл сессию при молчащих соединениях первого"


def test_a_word_with_a_field_out_of_form_is_dropped_and_the_session_lives(w):
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    bad = {**words.body("upd_ack"), "id": 12345}
    conn.send(raw_word(gw, "upd_ack", bad))
    conn.send(gw.word("upd_ack", words.body("upd_ack")))
    got = until(lambda: w.trail.of("rider.upd.word"))
    assert [a["msg"].body["id"] for a in got] == [words.UPD_ID], "слово не по форме дошло до верхнего модуля"
    assert w.slots.channel_alive(1)


# ── верхние модули (`Rider`) ─────────────────────────────────────────────────

def test_every_rider_hears_the_opening_with_the_gateway_version(w):
    gw = w.usable_slot(1)
    w.listen()
    w.session(1)
    for family in ("upd", "quorum", "restore"):
        # верхние слышат открытие последними, после слов частей: ждать факта, а не читать сразу за `session`
        assert until(lambda: w.trail.of(f"rider.{family}.opened") == [{"slot": 1, "version": gw.agent}]), family


def test_the_words_of_a_rider_at_the_opening_go_into_the_session(w):
    w.usable_slot(1)
    w.up.rider("upd").replies["opened"] = [("upd", words.body("upd"))]
    w.listen()
    conn, _ = w.session(1)
    assert conn.take("upd").body["id"] == words.UPD_ID, "слово верхнего модуля при открытии не ушло шлюзу"


def test_a_rider_answer_goes_back_in_the_same_session(w):
    gw = w.usable_slot(1)
    w.up.rider("upd").replies["word"] = [("upd_commit", {"id": words.UPD_ID})]
    w.listen()
    conn, _ = w.session(1)
    conn.send(gw.word("upd_ack", words.body("upd_ack")))
    msg = conn.take("upd_commit")
    assert msg.body == {"id": words.UPD_ID}
    heard = w.trail.of("rider.upd.word")
    assert [a["msg"].kind for a in heard] == ["upd_ack"], "слово семейства upd ушло не своему модулю"
    assert w.trail.of("rider.quorum.word") == [] and w.trail.of("rider.restore.word") == []


def test_every_rider_gets_each_snapshot(w):
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.send(gw.snap())
    for family in ("upd", "quorum", "restore"):
        assert until(lambda: [a["slot"] for a in w.trail.of(f"rider.{family}.snapshot")] == [1]), family


def test_every_rider_hears_the_close(w):
    w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.close()
    for family in ("upd", "quorum", "restore"):
        assert until(lambda: [a["slot"] for a in w.trail.of(f"rider.{family}.closed")] == [1]), family


def test_a_hello_without_the_form_ends_the_session_like_any_hello_out_of_form(w, caplog):
    """Приветствие без постоянной части формы 5.x — приветствие не по форме: тот же отказ `damaged` и та же строка
    журнала, слот пригоден, событий нет; отдельной ветки «чужой формы» нет."""
    gw = w.usable_slot(1)
    w.listen()
    body = gw.hello_body()
    body.pop("line")
    body.pop("agent", None)
    conn = w.connect(1)
    conn.hello(gw.hello_raw(body))
    assert conn.rest() == b""
    assert until(lambda: fault(w, 1) == "damaged"), fault(w, 1)
    assert w.slots.get(1).usable is True and w.slots.channel(1).other is None
    assert w.events("slots").kinds() == []
    got = [r.getMessage() for r in caplog.records if r.name == "awgbot.agent.slots" and "не по форме" in r.getMessage()]
    assert got and got[0].startswith("slots: канал — слот 1: приветствие не по форме"), got
