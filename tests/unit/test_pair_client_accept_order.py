"""Канал пары, принимающая сторона (runtime/pairlink/client.py `_pairing_loop`):
на `pair_ok` сначала уходит `pair_admin` (на ключах приглашения), и только
после него пара записывается и линк переводится на новые ключи
(`reserve_accept_commit`); `pair_admin` не ушёл — пары нет
(`reserve_accept_abort("link")`), событие «refused» с причиной link. Базы двух
серверов — копии одной (`PairSameLine`): пригласившему уходит `pair_refused` с
причиной, и только потом сопряжение снимается здесь — без слова его приглашение
висело бы до срока без объяснения.

Сервисы и `send_line` подменены записью вызовов в один журнал — порядок и
есть предмет проверки.

Цена ошибки: линк на новых ключах до ответа — пригласивший живёт на ключах
приглашения, `pair_admin` до него не доходит, у одной стороны пара, у другой
приглашение, и ни одна сессия больше не поднимается; пара, записанная при
неушедшем ответе, — та же половина пары.
"""
from __future__ import annotations

import pytest

from awgbot.runtime import pairlink
from awgbot.runtime.pairlink import client as client_mod

pytestmark = pytest.mark.unit


class _Svc:
    def __init__(self, log: list):
        self.log = log

    def reserve_accept_ok_in(self, msg):
        self.log.append("accept_ok_in")
        return {"sealed": "DUMMY-sealed"}

    def reserve_accept_commit(self):
        self.log.append("commit")

    def reserve_accept_abort(self, why):
        self.log.append(f"abort:{why}")

    def reserve_invite(self):
        return {"id": "DUMMY-invite"}

    def reserve_peer(self):
        return {"name": "Beta"}

    def reserve_linked_msg(self):
        return {}


@pytest.fixture()
def run(monkeypatch):
    log: list = []
    events: list = []

    async def on_event(name, st, extra):
        events.append((name, extra))
    monkeypatch.setattr(pairlink, "_on_event", on_event)

    async def go(sent_ok, sent: list | None = None):
        async def send_line(sess, kind, body=None):
            log.append(f"send:{kind}")
            if sent is not None:
                sent.append((kind, body))
            if isinstance(sent_ok, Exception):
                raise sent_ok
            return sent_ok
        monkeypatch.setattr(client_mod, "send_line", send_line)
        c = client_mod.PairClient(_Svc(log))
        await c._pairing_loop(None, object(), {"t": "pair_ok", "sealed": "DUMMY"}, 0)
        return c, log, events
    return go


async def test_pair_admin_goes_before_the_link_moves_to_the_new_keys(run):
    c, log, events = await run(True)
    assert log == ["accept_ok_in", "send:pair_admin", "commit"], \
        f"линк на новые ключи раньше ответа пригласившему: {log}"
    assert [e[0] for e in events] == ["linked"] and c._confirmed and not c._dead


async def test_pair_admin_that_did_not_go_writes_no_pair(run):
    c, log, events = await run(False)
    assert log == ["accept_ok_in", "send:pair_admin", "abort:link"], f"пара записана без ответа: {log}"
    assert events == [("refused", {"why": "link"})] and c._dead


async def test_a_same_line_refusal_is_told_to_the_inviter_before_the_abort(run, monkeypatch):
    from awgbot.domain.services.reserve.pairing import PairSameLine

    def same_line(self, msg):
        self.log.append("accept_ok_in")
        raise PairSameLine("DUMMY")
    monkeypatch.setattr(_Svc, "reserve_accept_ok_in", same_line)
    sent: list = []
    c, log, events = await run(True, sent)
    assert log == ["accept_ok_in", "send:pair_refused", "abort:same_line"], f"пригласившему причина не названа: {log}"
    assert sent == [("pair_refused", {"reason": "same_line"})]
    assert events == [("refused", {"why": "same_line"})] and c._dead and not c._confirmed


async def test_a_refusal_word_that_did_not_go_still_aborts_the_pairing(run, monkeypatch):
    from awgbot.domain.services.reserve.pairing import PairSameLine

    def same_line(self, msg):
        raise PairSameLine("DUMMY")
    monkeypatch.setattr(_Svc, "reserve_accept_ok_in", same_line)
    c, log, events = await run(ConnectionError("DUMMY"))
    assert log[-1] == "abort:same_line" and events == [("refused", {"why": "same_line"})] and c._dead


# ── пригласивший без новой формы канала пары ────────────────────────────────

async def test_an_inviter_without_the_new_form_is_refused_at_once_with_its_own_words(monkeypatch):
    """Пригласивший — сервер прежнего выпуска: тело сопряжения отказывает своим исключением, и попытка
    закрывается сразу — пригласившему слово отказа, сопряжение снято здесь, человеку слова причины.
    Иначе исключение уводило в переподключения, и через три попытки принявший видел бы «не отвечает»."""
    from awgbot.domain.services.reserve.pairing import PairPeerOld
    log: list = []
    events: list = []
    sent: list = []

    class _Old(_Svc):
        def reserve_accept_eph_in(self, body):
            self.log.append("eph_in")
            raise PairPeerOld("DUMMY-why")

    async def on_event(name, st, extra):
        events.append((name, extra))
    monkeypatch.setattr(pairlink, "_on_event", on_event)

    async def send_line(sess, kind, body=None):
        log.append(f"send:{kind}")
        sent.append((kind, body))
        return True
    monkeypatch.setattr(client_mod, "send_line", send_line)
    monkeypatch.setattr(client_mod.pairproto, "check", lambda proto, kind, msg, side: dict(msg))
    c = client_mod.PairClient(_Old(log))
    await c._pairing_loop(None, object(), {"t": "pair_eph"}, 0)
    assert log == ["eph_in", "send:pair_refused", f"abort:{PairPeerOld.reason}"], log
    assert sent == [("pair_refused", {"reason": PairPeerOld.reason})]
    assert events == [("refused", {"why": PairPeerOld.reason, "text": "DUMMY-why"})], events
    assert c._dead, "цикл сопряжения не вышел насовсем — принявший переподключался бы к тому же отказу"
