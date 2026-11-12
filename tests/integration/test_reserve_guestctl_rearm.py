"""Возврат права записи и Telegram гостю по локальному каналу (runtime/pairlink/guestctl.py) на настоящем
unix-сокете: кнопка ждёт ответа гостя «пишу» (`jro{e: 0, rearm}`); по ответу слушатель канала сперва
даёт гостю слово «ставь» (`tg{go, foreign}`), затем `tg_retake` — и только если бот резерва решил вернуть
Telegram; пока гость не подтвердил вебхук, `tg_retake` повторяется на его hello.

Цена ошибки: `tg_retake` раньше слова «ставь» — гость не ставит вебхук и остаётся с чужим, надзор
снова его ограждает; ответ гостя, потерянный между гостем и кнопкой, — администратор видит «нет
связи», хотя запись вернулась; `tg_retake`, не повторённый после разрыва сессии, — гость пишет без
Telegram, а прежний вебхук оградит его на ближайшем надзоре; неперенесённые правки — молча.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import types

import pytest

from awgbot.runtime.pairlink import guestctl
from tests.integration.test_reserve_guestctl import _GuestSvc, _ResSvc, _until

pytestmark = pytest.mark.integration


class _Res(_ResSvc):
    def __init__(self):
        super().__init__()
        self.tg_back = True                       # решение бота резерва: вернуть гостю Telegram
        self.pending = False
        self.done: list[dict] = []
        self.ro: list[dict] = []

    def reserve_guest_tg_view(self):
        return {"go": bool(self.done), "foreign": bool(self.done)}

    def reserve_guest_rearm_done(self, body):
        self.done.append(dict(body))
        return [("guest", "tg_retake", {})] if self.tg_back else []

    def reserve_guest_rearm_tg_pending(self):
        return self.pending

    def reserve_guest_ro_in(self, body):
        self.ro.append(dict(body))


class _Guest(_GuestSvc):
    def __init__(self):
        super().__init__()
        self.reply: list[tuple[str, dict]] = [("jro", {"e": 0, "rearm": True})]
        self.words: list[tuple[str, dict]] = []
        self.go_at_retake: list[bool] = []
        self.client = None

    def guest_jrn_in(self, kind, body):
        self.words.append((kind, dict(body)))
        return list(self.reply) if kind == "takeover" else []

    def guest_tg_hold_clear(self):
        # `tg_retake`: слово «ставь» к этой минуте уже должно быть у гостя
        self.go_at_retake.append(bool(self.client and self.client.tg_go and self.client.tg_foreign_ack))


async def _pair(res: _Res, gst: _Guest):
    d = tempfile.mkdtemp(prefix="rg", dir="/tmp")
    path = os.path.join(d, "g.sock")
    server = guestctl.GuestCtlServer(res, path)
    client = guestctl.GuestCtlClient(gst, path)
    gst.client = client
    await server.ensure()
    client.start()
    assert await _until(lambda: server.connected() and server.online_count == 3), "гость не подключился"
    return types.SimpleNamespace(server=server, client=client, res=res, guest=gst, path=path, dir=d)


@pytest.fixture()
async def pair():
    p = await _pair(_Res(), _Guest())
    yield p
    await p.client.stop()
    await p.server.stop()
    shutil.rmtree(p.dir, ignore_errors=True)


async def test_the_button_gets_the_answer_and_telegram_goes_after_the_word_to_set_it(pair):
    got = await pair.server.rearm({"rearm": True})
    assert got == {"superseded": 0}, got
    assert [(k, b.get("rearm")) for k, b in pair.guest.words] == [("takeover", True)], pair.guest.words
    assert await _until(lambda: pair.client.retake.is_set()), "Telegram гостю не вернули"
    assert pair.guest.go_at_retake == [True], "tg_retake пришёл раньше слова «ставь»"
    assert pair.res.done == [{"superseded": 0}] and pair.res.ro == [], "ответ на rearm разобран как обычный jro"


async def test_the_answer_carries_the_number_of_superseded_tail_edits(pair):
    pair.guest.reply = [("jro", {"e": 0, "rearm": True, "superseded": 4})]
    assert await pair.server.rearm({"rearm": True}) == {"superseded": 4}
    assert pair.res.done == [{"superseded": 4}]


@pytest.mark.parametrize("superseded", ["4", True, -1, 2.5])
async def test_a_superseded_count_of_the_wrong_kind_is_not_a_number(pair, superseded):
    pair.guest.reply = [("jro", {"e": 0, "rearm": True, "superseded": superseded})]
    assert await pair.server.rearm({"rearm": True}) == {"superseded": 0}
    assert pair.server.connected(), "чужое значение порвало канал"


async def test_without_telegram_to_return_no_retake_goes(pair):
    pair.res.tg_back = False
    assert await pair.server.rearm({"rearm": True}) == {"superseded": 0}
    assert pair.res.done and not pair.client.retake.is_set()


async def test_no_answer_within_the_wait_is_none(pair):
    pair.guest.reply = []
    assert await pair.server.rearm({"rearm": True}, timeout=0.3) is None
    assert pair.server._rearm_wait is None


async def test_without_a_session_the_word_does_not_go(pair):
    await pair.client.stop()
    assert await _until(lambda: not pair.server.connected())
    assert await pair.server.rearm({"rearm": True}, timeout=0.3) is None
    assert pair.guest.words == []


async def test_a_late_answer_is_handled_the_same(pair):
    """Ответ позже срока кнопки — право записи гость уже взял: Telegram ему всё равно возвращают."""
    pair.guest.reply = []
    assert await pair.server.rearm({"rearm": True}, timeout=0.2) is None
    assert await pair.client.send("jro", {"e": 0, "rearm": True}) is True
    assert await _until(lambda: pair.client.retake.is_set()), "поздний ответ не вернул Telegram"
    assert pair.res.done == [{"superseded": 0}]


async def test_the_retake_is_repeated_on_hello_while_the_guest_has_not_confirmed():
    res, gst = _Res(), _Guest()
    res.pending = True
    p = await _pair(res, gst)
    try:
        assert await _until(lambda: p.client.retake.is_set()), "на hello tg_retake не повторён"
    finally:
        await p.client.stop()
        await p.server.stop()
        shutil.rmtree(p.dir, ignore_errors=True)
    res2, gst2 = _Res(), _Guest()
    p2 = await _pair(res2, gst2)
    try:
        assert not p2.client.retake.is_set(), "tg_retake на hello без возврата кнопкой"
    finally:
        await p2.client.stop()
        await p2.server.stop()
        shutil.rmtree(p2.dir, ignore_errors=True)


async def test_the_answer_to_rearm_is_not_repeated_by_the_channel_tick(pair):
    """Признаки ответа — не часть факта: такт канала не повторяет «пишу» ради них."""
    pair.guest.guest_jrn_ro = lambda: {"e": 0}
    assert await pair.server.rearm({"rearm": True}) == {"superseded": 0}
    for _ in range(2):
        assert await pair.client.send_online() is True
    assert await pair.client.send("blocks", {"addrs": []}) is True     # метка: всё, что раньше, уже разобрано
    assert await _until(lambda: any(w[0] == "blocks" for w in pair.server._words))
    assert pair.res.ro == [], f"ответ на rearm повторён тактом: {pair.res.ro}"
