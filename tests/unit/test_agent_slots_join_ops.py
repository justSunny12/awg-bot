"""Операции договора сопряжения шлюза на стенде модуля: шаги сессии сопряжения портом к слушателю
канала, закрытие сразу, запись для текстов бота, чтения экранов подключения, токен бота до кода и
события «подключение не доведено» / «возврат не удался» в телах.

- код: не совпал — шлюзу «код не совпал» с остатком попыток; верный — секреты живой сессии; третий
  неверный и вышедший срок — отказ шлюзу, возврат линка и слушатели заново сразу, не тактом; возврат
  не удался — слова в ответе, отметка «сказано» (такт не повторит сообщение), события нет;
- отмена — то же сразу; код уже принят — `failed{joined}`; заявки нет — `None`;
- команда: слушатель на адресе заявки, запись новой заявки и сообщение прежней команды слота;
- без слушателя (порта нет) шаги не делаются, возврат — всё равно сразу;
- такт и слушатель говорят администратору событием в той же транзакции, что факт: срок, «не
  доведено», снятие без итога агента, первая неудача возврата; отмена, код и «сказано» из чата —
  без события;
- токен бота до кода — в env слота без строки, ответ мессенджера запомнен; не той формы — `failed{bot}`.

Цена ошибки: шлюз не узнаёт, что код не совпал, и показывает прежний; отмена, ждущая такта, держит
интерфейс под токен до минуты; второе сообщение о сроке при каждом такте или ни одного; токен
нового шлюза не записан — бот шлюза не встанет после кода.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel import joinsas
from awgbot.agent.slots import model as m
from awgbot.agent.slots.acts.model import BotMe
from awgbot.agent.slots.join import live
from awgbot.agent.slots.join.ops import Join, Ports
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from tests import eventkit
from tests.slotsjoinstand import Stand

pytestmark = pytest.mark.unit


class Listener:
    """Слушатель канала процесса: шаги по порядку."""

    def __init__(self) -> None:
        self.steps: list[tuple[object, ...]] = []

    def wrong(self, slot: int, left: int) -> None:
        self.steps.append(("wrong", slot, left))

    def accepted(self, slot: int) -> None:
        self.steps.append(("accepted", slot))

    def refused(self, slot: int, why: str) -> None:
        self.steps.append(("refused", slot, why))

    def ensure(self) -> None:
        self.steps.append(("ensure",))

    def rebind(self) -> None:
        self.steps.append(("rebind",))


@pytest.fixture()
def st(tmp_path):
    live._LIVE.clear()
    stand = Stand(tmp_path / "join.db")
    stand.lsn = Listener()
    stand.q = eventkit.queue_at(tmp_path / "ev.db")
    stand.join = Join(stand.kernel, clock=stand.clock, ports=Ports(**{**stand.ports.__dict__, "listener": stand.lsn}),
                      events=stand.q)
    yield stand
    stand.close()
    live._LIVE.clear()


def _issued(st, **kw):
    got = st.join.join_issue(kw.pop("kind", "new"), kw.pop("slot", None), None, m.BotChoice(token=None, keep=True))
    st.lsn.steps.clear()
    return got


def _said(st) -> list[tuple[str, str, dict]]:
    return [(e.kind, e.variant, dict(e.fields)) for e in eventkit.take(st.q)]


# ── команда ──────────────────────────────────────────────────────────────────

def test_the_command_puts_the_listener_on_the_join_address_and_answers_the_record(st):
    got = st.join.join_issue("new", None, None, m.BotChoice(token=None, keep=True))
    assert st.lsn.steps == [("ensure",)], "слушатель на адресе линка заявки — сразу"
    rec = got.rec
    assert (rec.slot, rec.join, rec.kind, rec.state, rec.row, rec.no_bot, rec.msg) == (
        1, got.join, "new", "waiting", False, False, None)
    assert (rec.name, rec.version, rec.expires) == (live.new_device_name(1), "4.9.0", str(got.expires_at))
    assert got.stale is None and got.command.endswith(f"AWGJ1.DUMMY-1-{got.join}")
    assert st.join.get(1).get("bot") is None, "бот есть — решения «без бота» в заявке нет"


def test_without_a_token_and_without_keep_the_gateway_is_botless(st):
    st.join.join_issue("new", None, None, m.BotChoice(token=None))
    assert st.join.get(1)["bot"] == "off"
    assert st.join.join(1).no_bot


def test_a_new_command_of_the_slot_names_the_message_of_the_previous_one(st):
    st.slot(1)
    first = _issued(st, kind="replace", slot=1)
    st.join.join_message(1, 7, 70)
    assert st.join.join(1).msg == m_msg(7, 70)
    again = st.join.join_issue("same", 1, None, m.BotChoice(token=None, keep=True))
    assert again.stale == m_msg(7, 70) and again.join != first.join and again.rec.row


def m_msg(chat: int, message: int):
    from awgbot.agent.slots.join.model import JoinMsg
    return JoinMsg(chat=chat, message=message)


def test_the_screen_reads(st):
    got = _issued(st)
    assert st.join.join_wait(1, got.join) == "wait" and st.join.join_wait(1, "0" * 16) == "gone"
    st.connect(1)
    assert st.join.join_wait(1, got.join) == "ask"
    assert st.join.join_command(1, got.join) == got.command, "та же команда, что выдана"
    assert st.join.join_command(1, "0" * 16) == "", "чужая заявка — пусто"
    assert st.join.join(2) is None
    rec = st.join.join(1)
    assert (rec.state, rec.endpoints, [(h.addr, h.host) for h in rec.hosts]) == (
        "connected", ["203.0.113.50"], [("203.0.113.50", "gw-host")])
    assert st.join.join_peek() == 2, "следующей команде — слот мимо живой заявки"
    st.w.fleet_running = True
    with pytest.raises(ApiError) as e:
        st.join.join_peek()
    assert e.value.data["why"] == m.FLEET and e.value.data["detail"]


# ── код ──────────────────────────────────────────────────────────────────────

def test_a_wrong_code_tells_the_gateway_how_many_tries_are_left(st):
    got = _issued(st)
    st.connect(1)
    v = st.join.join_code(1, got.join, "AAAAAA")
    assert (v.result, v.left, v.revert) == ("wrong", 2, "")
    assert st.lsn.steps == [("wrong", 1, 2)]
    assert v.rec is not None and v.rec.join == got.join


def test_the_right_code_hands_the_secrets_to_the_live_session(st):
    got = _issued(st)
    side, _ = st.connect(1)
    v = st.join.join_code(1, got.join, joinsas.show(side.code))
    assert v.result == "ok" and st.lsn.steps == [("accepted", 1)]
    assert v.rec.state == "accepted" and v.rec.row, "строка слота — с верным кодом"


def test_the_third_wrong_code_closes_at_once(st):
    got = _issued(st)
    st.connect(1)
    for _ in range(2):
        st.join.join_code(1, got.join, "AAAAAA")
    st.lsn.steps.clear()
    v = st.join.join_code(1, got.join, "BBBBBB")
    assert (v.result, v.left, v.revert) == ("refused", 0, "")
    assert st.lsn.steps == [("refused", 1, "code"), ("rebind",)], "отказ шлюзу, затем слушатели"
    assert st.join.get(1) == {}, "возврат — сразу, не тактом"
    assert [c[1] for c in st.w.calls_of("link")][-1] == "--rekey", "первый слот — новые случайные ключи"
    assert _said(st) == [], "закрытие по коду администратор видит в самом сообщении"
    assert v.rec.kind == "new" and not v.rec.row


def test_an_expired_code_closes_and_says_so(st):
    got = _issued(st)
    st.connect(1)
    st.tick(live.JOIN_TTL + 1)
    v = st.join.join_code(1, got.join, "AAAAAA")
    assert v.result == "expired" and st.lsn.steps == [("refused", 1, "expired"), ("rebind",)]
    assert _said(st) == [(ev.evt_gateway_join_failed, "expired",
                          {"slot": {"id": 1, "name": live.new_device_name(1)}, "removed": True, "replace": False,
                           "until": str(got.expires_at)})]


def test_a_failed_revert_is_in_the_answer_and_told_once(st):
    got = _issued(st)
    st.connect(1)
    for _ in range(2):
        st.join.join_code(1, got.join, "AAAAAA")
    st.w.fail["--rekey"] = "DUMMY: скрипт линка занят"
    v = st.join.join_code(1, got.join, "BBBBBB")
    assert (v.result, v.revert) == ("refused", "DUMMY: скрипт линка занят")
    rec = st.join.get(1)
    assert rec["state"] == "closing" and rec["err_told"] == 1, "сказано сообщением — такт не повторит"
    assert _said(st) == [], "неудачу из чата администратор видит в сообщении — события нет"
    assert not st.join.revert_said(1, got.join, "DUMMY"), "второй раз не говорится"


# ── отмена ───────────────────────────────────────────────────────────────────

def test_cancel_closes_at_once_and_answers_the_record_as_it_was(st):
    st.slot(1)
    got = _issued(st, kind="replace", slot=1)
    closed = st.join.join_cancel(1, got.join)
    assert closed is not None and closed.revert == "" and closed.rec.kind == "replace" and closed.rec.row
    assert st.lsn.steps == [("refused", 1, "cancel"), ("rebind",)]
    assert st.join.get(1) == {} and "--join-revert" in [c[1] for c in st.w.calls_of("link")]
    assert _said(st) == []
    assert st.join.join_cancel(1, got.join) is None, "заявки нет — пусто"


def test_cancel_after_the_right_code_is_refused(st):
    got = _issued(st)
    side, _ = st.connect(1)
    st.join.join_code(1, got.join, joinsas.show(side.code))
    with pytest.raises(ApiError) as e:
        st.join.join_cancel(1, got.join)
    assert e.value.data["why"] == m.JOINED


def test_without_a_listener_the_steps_are_skipped_and_the_revert_is_still_at_once(tmp_path):
    live._LIVE.clear()
    stand = Stand(tmp_path / "bare.db")
    try:
        got = stand.join.join_issue("new", None, None, m.BotChoice(token=None, keep=True))
        assert stand.join.join_cancel(1, got.join).revert == "" and stand.join.get(1) == {}
    finally:
        stand.close()
        live._LIVE.clear()


# ── такт и слушатель говорят сами ────────────────────────────────────────────

def test_the_tick_says_a_join_not_finished_with_the_revert(st):
    got = _issued(st)
    st.tick(live.JOIN_TTL + 1)
    closed = st.join.tick()
    assert [c["event"] for c in closed] == ["expired"] and _said(st) == [], "до возврата — молча"
    assert st.join.close(1, "expired") == ""
    assert [(k, v, f["until"]) for k, v, f in _said(st)] == [(ev.evt_gateway_join_failed, "expired",
                                                              str(got.expires_at))]


def test_a_stuck_join_and_a_replacement_say_their_words(st):
    st.slot(1)
    got = _issued(st, kind="replace", slot=1)
    side, _ = st.connect(1)
    st.join.join_code(1, got.join, joinsas.show(side.code))
    eventkit.take(st.q)
    st.tick(live.JOIN_TTL + 1)
    assert [c["event"] for c in st.join.tick()] == ["stuck"]
    assert st.join.close(1, "stuck") == ""
    assert _said(st) == [(ev.evt_gateway_join_failed, "stuck",
                          {"slot": {"id": 1, "name": "slot-1"}, "removed": False, "replace": True})]


def test_a_linked_join_without_the_agent_word_is_dropped_and_said(st):
    got = _issued(st)
    side, _ = st.connect(1)
    st.join.join_code(1, got.join, joinsas.show(side.code))
    st.join.linked(1)
    eventkit.take(st.q)
    st.tick(25 * 3600)
    assert [c["event"] for c in st.join.tick()] == ["stale"]
    assert st.join.get(1) == {}
    assert [(k, v, f["removed"]) for k, v, f in _said(st)] == [(ev.evt_gateway_join_failed, "stale", False)]


def test_the_listener_says_a_failed_revert_once(st):
    got = _issued(st)
    st.tick(live.JOIN_TTL + 1)
    st.join.tick()
    st.w.fail["--rekey"] = "DUMMY: занято"
    err = st.join.close(1, "expired")
    assert err == "DUMMY: занято" and _said(st) == []
    assert st.join.revert_said(1, got.join, err)
    assert _said(st) == [(ev.evt_gateway_join_failed, "revert_failed",
                          {"slot": {"id": 1, "name": live.new_device_name(1)}, "removed": True, "replace": False,
                           "reason": "DUMMY: занято"})]
    assert not st.join.revert_said(1, got.join, err) and _said(st) == [], "повтор такта — молча"
    st.w.fail.clear()
    assert st.join.close(1, "expired") == ""
    assert [v for _k, v, _f in _said(st)] == ["expired"], "возврат удался тактом — тогда и «срок вышел»"


def test_told_from_the_chat_is_silent(st):
    got = _issued(st)
    assert st.join.revert_told(1, got.join) and _said(st) == []


# ── токен бота до кода ───────────────────────────────────────────────────────

def test_the_join_token_goes_to_the_slot_without_a_row_and_remembers_the_bot(tmp_path):
    from tests.slotslinkstand import Stand as LinkStand
    ls = LinkStand(tmp_path / "link.db")
    try:
        assert ls.w.gws.get(3) is None
        ls.token.join_bot_put(3, "3333333333:DUMMYDUMMYDUMMYDUMMYDUMMY", BotMe(id=3333333333, username="gw3_bot",
                                                                                name="Шлюз 3"))
        assert ls.w.tokens[3] == "3333333333:DUMMYDUMMYDUMMYDUMMYDUMMY"
        assert ls.token.identity_cached(3) == {"username": "gw3_bot", "name": "Шлюз 3"}
        assert not ls.token.pushed(3, "3333333333:DUMMYDUMMYDUMMYDUMMYDUMMY"), "метку «едет шлюзу» ставит код"
        ls.token.join_bot_put(3, "3333333333:DUMMYDUMMYDUMMYDUMMYDUMMZ")
        assert ls.token.identity_cached(3) == {}, "без ответа мессенджера — не запоминается"
        with pytest.raises(ApiError) as e:
            ls.token.join_bot_put(3, "not-a-token-not-a-token")
        assert (e.value.data["why"], e.value.data["bot"]) == (m.BOT, "refused") and e.value.data["detail"]
    finally:
        ls.close()
