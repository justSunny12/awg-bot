"""`awg-bot join <токен>` — действие `begin` через агента: разбор токена, линк на его ключах в карантине, запись
сопряжения, остатки прошлого подключения — прочь; отказы кодами; повтор той же команды линк не трогает.

Цена ошибки: кривой или просроченный токен трогает линк — шлюз без связи с прежним сервером; токен в данных отказа —
закрытый ключ линка в журнале; повтор той же команды переставляет линк и рвёт идущий код; ответы прошлому серверу
уходят новому; шлюз, которому сервер отказал, не может подключиться новой командой.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire import token as wtoken
from awgbot.agent.wire.gwchan import wgconf
from awgbot.proto.errors import ApiError, HostRefusal
from tests5.kit import refused

from ._make import (CHANNEL_PORT, GW_ADDR, GW_PRIV, JID, JID2, LINK_PORT, SERVER_HOST, VPS_PUB, ServerSide, b64,
                    command, moment_of, server_word, token, unix)


def _refusal(fn, *args) -> ApiError:
    """Отказ глазами клиента: отказ службы хоста, отпущенный телом, клиент получает формой хука диспетчера."""
    return refused(fn, *args)


def test_begin_puts_the_link_on_the_token_keys_with_the_quarantine(w):
    got = w.p.api.begin(token(w.st.clock))
    assert len(w.scene.quarantine) == 1, "линк по токену не поднят (или поднят дважды)"
    text, port = w.scene.quarantine[0]
    c = wgconf.parse(text)
    assert c.get("Interface", "PrivateKey") == b64(GW_PRIV) and c.get("Peer", "PublicKey") == b64(VPS_PUB)
    assert c.get("Interface", "Address") == f"{GW_ADDR}/30"
    assert c.get("Peer", "Endpoint") == f"{SERVER_HOST}:{LINK_PORT}"
    assert port == CHANNEL_PORT
    assert (got.phase, got.until) == ("pairing", moment_of(unix(w.st.clock.now()) + 3600))
    assert w.p.api.progress() == got and w.p.api.phase() == "pairing"


def test_the_progress_names_the_number_of_the_token(w):
    assert w.p.api.begin(token(w.st.clock)).id == JID and w.p.api.progress().id == JID
    w.p.api.begin(token(w.st.clock, join_id=JID2))
    assert w.p.api.progress().id == JID2, "ход другой команды назван номером прежней"


def test_the_whole_command_line_is_taken_as_the_token(w):
    """Человек вставляет команду целиком, как её показал бот сервера."""
    assert w.p.api.begin(command(w.st.clock)).phase == "pairing"
    assert len(w.scene.quarantine) == 1


def test_a_new_command_drops_the_previous_answers_and_lifts_the_hold(w):
    w.p.api.begin(token(w.st.clock))
    assert len(w.scene.channel.calls_of("queue_drop")) == 1, "ответы прошлому серверу уйдут новому первыми словами"
    assert w.scene.holds and w.scene.holds[-1] is False, "стук к серверу остался остановленным после новой команды"
    assert True not in w.scene.holds and w.scene.reconnects == 1, \
        "сессия прошлого сервера закрывается переподключением, а не остановкой и снятием подряд"


def test_a_refused_pairing_stops_knocking_until_a_new_command(w):
    w.p.api.begin(token(w.st.clock))
    w.p.word("join_refused", server_word("join_refused", {"why": "code"}))
    assert w.scene.holds[-1] is True, "шлюз, которому отказали, стучится дальше"
    drops = len(w.scene.channel.calls_of("queue_drop"))
    w.p.api.begin(token(w.st.clock, join_id=JID2))
    assert w.scene.holds[-1] is False and len(w.scene.channel.calls_of("queue_drop")) == drops + 1
    assert len(w.scene.quarantine) == 2 and w.p.api.phase() == "pairing"



def test_a_new_command_forgets_the_questions_of_the_previous_server_inside_its_write(w):
    """Вопросы прежнего сервера снимаются в транзакции записи сопряжения, один раз на команду; повтор той же
    команды — не новое подключение."""
    w.p.api.begin(token(w.st.clock))
    assert w.scene.forgets == [True], "вопросы прежнего сервера не сняты или сняты вне транзакции записи"
    w.p.api.begin(token(w.st.clock))
    assert w.scene.forgets == [True], "повтор той же команды снова снимает вопросы"
    w.p.api.begin(token(w.st.clock, join_id=JID2))
    assert w.scene.forgets == [True, True]


def test_a_command_whose_link_did_not_come_up_forgets_nothing(w):
    w.scene.quarantine_outcome = "failed"
    _refusal(w.p.api.begin, token(w.st.clock))
    assert w.scene.forgets == []


def test_a_failed_forget_rolls_back_the_new_pairing(w):
    """Отказ держателя вопросов откатывает запись новой команды: ход — прежнего сопряжения."""
    w.p.api.begin(token(w.st.clock))
    w.scene.forget_error = RuntimeError("DUMMY")
    with pytest.raises(RuntimeError):
        w.p.api.begin(token(w.st.clock, join_id=JID2))
    assert w.p.api.progress().id == JID, "запись новой команды пережила отказ держателя вопросов"


def _flipped(text: str) -> str:
    """Тот же токен с порченым знаком в середине — сумма не сходится."""
    i = len(text) // 2
    return text[:i] + ("B" if text[i] != "B" else "C") + text[i + 1:]


@pytest.mark.parametrize("make", [lambda c: "AWGJ1.short-garbage-0000", lambda c: "AWGX1." + "A" * 60,
                                  lambda c: _flipped(token(c))], ids=["damaged", "not_ours", "checksum"])
def test_a_bad_token_is_refused_by_code_and_touches_nothing(w, make):
    e = _refusal(w.p.api.begin, make(w.st.clock))
    assert e.name == "invalid" and (e.data or {}).get("why") == "token"
    assert (e.data or {}).get("check") in wtoken.TokenWhy.__args__, e.data        # type: ignore[attr-defined]
    assert w.scene.quarantine == [] and w.p.api.progress() is None


def test_an_expired_token_is_refused_and_touches_nothing(w):
    tok = token(w.st.clock, ttl_s=60)
    w.st.clock.shift(seconds=120)
    e = _refusal(w.p.api.begin, tok)
    assert (e.name, (e.data or {}).get("why")) == ("failed", "expired")
    assert w.scene.quarantine == [] and w.p.api.progress() is None


def test_a_token_of_an_older_line_is_refused_as_version(w):
    """Сопряжения с другой линией нет: выпуск ниже своей линии — заведомо другая линия."""
    e = _refusal(w.p.api.begin, token(w.st.clock, version="4.2.0"))
    assert (e.name, (e.data or {}).get("why")) == ("failed", "version")
    assert w.scene.quarantine == [] and w.p.api.progress() is None


def test_a_link_that_did_not_come_up_leaves_no_pairing(w):
    w.scene.quarantine_outcome = "failed"
    e = _refusal(w.p.api.begin, token(w.st.clock))
    assert (e.name, (e.data or {}).get("why")) == ("failed", "link")
    assert w.p.api.progress() is None, "запись сопряжения без линка — агент уйдёт в сопряжение без связи"


def test_a_host_refusal_on_the_link_leaves_no_pairing_either(w):
    w.scene.quarantine_outcome = HostRefused(HostRefusal(op="link.gw_join", code="unavailable", why="connect",
                                                        detail="DUMMY"))                     # type: ignore[arg-type]
    e = _refusal(w.p.api.begin, token(w.st.clock))
    assert e.name in ("failed", "unavailable")
    if e.name == "failed":
        assert (e.data or {}).get("why") == "link"
    assert w.p.api.progress() is None


@pytest.mark.parametrize("stage", ["code_shown", "accepted"])
def test_the_same_command_again_only_follows(w, stage):
    """Та же команда ещё идёт — линк не трогается, эфемерный ключ тот же (код на экране не меняется), ответ — ход."""
    tok = token(w.st.clock)
    w.p.api.begin(tok)
    hello = dict(w.p.part.hello())
    srv = ServerSide(hello)
    w.p.word("join_eph", srv.eph_word(w.st.clock))
    if stage == "accepted":
        w.p.word("join_ok", srv.ok_word())
    before = w.p.api.progress()
    again = w.p.api.begin(tok)
    assert len(w.scene.quarantine) == 1, "повтор той же команды переставил линк"
    assert again == before and dict(w.p.part.hello()).get("eph") == hello["eph"]


def test_a_new_command_displaces_a_change_of_keys_of_the_previous_connection(w):
    """Остаток смены ключей прошлого подключения больше не блокирует новое подключение (раньше — сутки)."""
    w.scene.rk_busy = True
    assert w.p.api.begin(token(w.st.clock)).phase == "pairing"
    assert len(w.scene.quarantine) == 1


def test_neither_the_token_nor_its_key_reaches_a_refusal_or_the_progress(w):
    tok = token(w.st.clock, ttl_s=60)
    w.st.clock.shift(seconds=120)
    e = _refusal(w.p.api.begin, tok)
    assert tok not in repr(e.data) and b64(GW_PRIV) not in repr(e.data)
    fresh = token(w.st.clock, join_id=JID)
    got = w.p.api.begin(fresh)
    for text in (repr(got), repr(w.p.api.progress()), repr(w.p.api.phase())):
        assert fresh not in text and b64(GW_PRIV) not in text, "токен или ключ линка в ответе чтения"
