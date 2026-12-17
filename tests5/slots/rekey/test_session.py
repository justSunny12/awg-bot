"""Смена ключей линка и бот шлюза через канал слота: предложение шлюзу, его согласие и отказ, фиксация, сбой шага,
откат на прежние ключи; кто бот шлюза — по снимку канала.

Второй конец — подставной шлюз над настоящим проводом; транспорт слушателя — место стенда S8 (`join/_make.dial`):
пока его нет, тесты этого файла падают на подключении.

Цена ошибки: сервер переключается на новые ключи без согласия шлюза или после его отказа — линк без связи;
сбой фиксации оставляет сервер на ключах, которых у шлюза нет; о сделанной смене сказано много раз или не сказано;
имя бота шлюза выдумано, когда шлюз его не назвал.
"""
from __future__ import annotations

from awgbot.agent.slots import model as m
from awgbot.core.model import Ran

from .._make import TOKEN, link_name
from ..join._make import GW_ME, Session, fields, first_of, link_steps

DONE, FAILED = "evt_gateway_rekey_done", "evt_gateway_rekey_failed"
RESEND_S = 300                                  # приглашение без ответа в живой сессии — повтор не раньше


def _online(w, n=1):
    gw = w.slot(n)
    s = Session(w, gw, n)
    s.send(gw.hello())
    return gw, s


def _offered(w):
    gw, s = _online(w)
    with w.acts():
        started = w.slots.rekey(1)
    nxt = first_of(s.read(), "link_next")
    return gw, s, started, nxt


def test_a_gateway_on_line_gets_the_offer_at_once(w):
    gw, s, started, nxt = _offered(w)
    assert started.sent is True, "шлюз на связи, а предложение не ушло"
    assert nxt.body["fp"] == started.rekey.print and "conf" in nxt.body and not nxt.body.get("auto")


def test_an_offline_gateway_gets_the_offer_when_it_comes(w):
    gw = w.slot(1)
    with w.acts():
        assert w.slots.rekey(1).sent is False
    s = Session(w, gw, 1)
    got = s.send(gw.hello())
    assert first_of(got, "link_next").body["fp"] == w.slots.rekey_state(1).print


def test_a_declined_offer_drops_the_new_keys_and_is_told_once(w):
    gw, s, started, nxt = _offered(w)
    w.trail.clear()
    s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "declined"}))
    steps = link_steps(w, link_name(1))
    assert ("link.slot_rekey", "commit") not in steps, "сервер переключился после отказа шлюза"
    assert any(x[0] == "link.slot_rekey" and x[1] in ("drop", "revert") for x in steps)
    assert w.slots.rekey_state(1).busy is False
    got = w.events("slots").of(FAILED)
    assert [(e.variant, fields(e)) for e in got] == [("refused", {"slot": 1, "reason": "unknown"})]


def test_an_answer_about_another_change_is_ignored(w):
    gw, s, started, nxt = _offered(w)
    w.trail.clear()
    s.send(gw.word("link_ack", {"id": "0" * 12, "state": "declined"}))
    assert w.slots.rekey_state(1).busy is True and w.events("slots").of(FAILED) == []
    assert link_steps(w, link_name(1)) == []


def _offers(s):
    return [m for m in s.read() if m.kind == "link_next"]


def test_an_unanswered_offer_is_repeated_in_the_same_session_after_five_minutes(w):
    """Шлюз промолчал на приглашение (не прочитал стоящий конфиг линка): такт сроков повторяет его в той же сессии
    не раньше `RESEND_S` и снова ждёт столько же — секрет линка не читается каждый такт."""
    gw, s, started, nxt = _offered(w)
    w.clock.shift(seconds=RESEND_S - 30)
    w.tick("slots.terms")
    assert _offers(s) == [], "повтор раньше срока"
    w.clock.shift(seconds=60)
    w.tick("slots.terms")
    again = _offers(s)
    assert [m.body["id"] for m in again] == [nxt.body["id"]], "приглашение без ответа не повторено"
    w.clock.shift(seconds=60)
    w.tick("slots.terms")
    assert _offers(s) == [], "повтор каждый такт"
    w.clock.shift(seconds=RESEND_S)
    w.tick("slots.terms")
    assert [m.body["id"] for m in _offers(s)] == [nxt.body["id"]]


def test_an_answered_offer_is_not_repeated(w):
    gw, s, started, nxt = _offered(w)
    s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "declined"}))
    w.clock.shift(seconds=RESEND_S + 60)
    w.tick("slots.terms")
    assert _offers(s) == [], "приглашение повторено после ответа шлюза"


def test_an_offer_answered_just_before_its_repeat_is_not_repeated_after_link_go(w):
    """Шлюз ответил `ready` впритык к повтору приглашения: `link_go` ушёл, сторона сервера ещё не переключилась
    (стадия «переключается»), отметке отправки приглашения уже больше `RESEND_S` — такт сроков приглашение не
    повторяет: смена идёт, предлагать нечего."""
    gw, s, started, nxt = _offered(w)
    w.clock.shift(seconds=RESEND_S - 10)
    got = s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"}))
    assert first_of(got, "link_go").body["id"] == nxt.body["id"]
    w.clock.shift(seconds=20)
    w.tick("slots.terms")
    assert _offers(s) == [], "приглашение повторено после link_go"
    assert not s.conn.closed


def test_ready_gives_link_go_and_the_switch_is_told_done_once(w):
    gw, s, started, nxt = _offered(w)
    got = s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"}))
    assert first_of(got, "link_go").body["id"] == nxt.body["id"]
    assert ("link.slot_rekey", "commit") not in link_steps(w, link_name(1)), "переключился раньше, чем ушёл link_go"
    assert w.sched("slots").pending == {"slots.rekey_commit": (2, 0)}, "переключение не через 2 с планировщиком"
    w.due()                                         # срок вышел: такт переключения
    assert ("link.slot_rekey", "commit") in link_steps(w, link_name(1))
    assert s.conn.closed, "сессия на прежних ключах пережила переключение"
    again = Session(w, gw, 1)                       # шлюз пришёл на новых ключах
    again.send(gw.hello())
    Session(w, gw, 1).send(gw.hello())
    assert [fields(e) for e in w.events("slots").of(DONE)] == [{"slot": 1}], "о сделанной смене — не один раз"
    assert w.slots.rekey_state(1).busy is False


def test_a_failed_commit_keeps_the_old_keys_and_says_so(w):
    """Правило 43: линк на новых ключах не поднялся — прежние назад; сбой — событием с кодом причины."""
    gw, s, started, nxt = _offered(w)
    w.host_answer("link.slot_rekey", lambda **a: Ran(end="refused", why="link_down_reverted", text="DUMMY")
                  if a["step"] == "commit" else Ran(end="ok", how="dropped"))
    s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"}))
    w.due()
    got = w.events("slots").of(FAILED)
    assert [e.variant for e in got] == ["commit_failed"] and got[0].fields.get("reason") == "link_down_reverted"
    assert w.slots.rekey_state(1).busy is False
    assert w.events("slots").of(DONE) == []


def test_the_bot_of_the_gateway_comes_from_the_snapshot(w):
    """Имя бота шлюза — из перечня адаптеров снимка канала, а не запросом к мессенджеру."""
    gw, s = _online(w)
    s.send(gw.snap(adapters=[{"p": "telegram", "handle": "gw_snap_bot", "name": "Gw snap"}]))
    want = m.BotIdent(provider="telegram", handle="gw_snap_bot", name="Gw snap")
    assert w.slots.channel(1).bot == want
    assert w.slots.bot(1).identity == want


def test_a_snapshot_without_the_bot_adapter_names_no_bot(w):
    """Бот шлюза не работает (адаптера в снимке нет) — бот не назван, но и «шлюза без бота» нет."""
    gw, s = _online(w)
    s.send(gw.snap(adapters=[]))
    assert w.slots.channel(1).bot is None


def test_a_bot_put_to_a_gateway_on_line_goes_now(w):
    gw, s = _online(w)
    with w.acts():
        assert w.slots.bot_put(1, TOKEN, GW_ME).online is True
