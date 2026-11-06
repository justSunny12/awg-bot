"""tgsend: сообщение администратору из процесса без бота (команда терминала) —
отправить с номером, убрать.

Цена ошибки: номер сообщения о проверке входа потерян — её итог не уберёт
кнопку отката, и под старым сообщением останется действие к тому, чего уже
нет; отказ Telegram, ставший исключением, — упавшая команда терминала
посреди проверки входа.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse

import pytest

from awgbot.common import config
from awgbot.infra import tgsend

pytestmark = pytest.mark.unit


class _Api:
    """Bot API: ответ на метод — тело JSON или исключение; `calls` — (метод, параметры)."""

    def __init__(self, monkeypatch):
        self.calls: list = []
        self.answers: dict = {}
        monkeypatch.setattr(config, "BOT_TOKEN", "123:abc")
        monkeypatch.setattr(config, "ADMIN_ID", 777)
        monkeypatch.setattr(tgsend.net4, "urlopen", self.urlopen)

    def urlopen(self, req, timeout=None, data=None):
        method = req.full_url.rsplit("/", 1)[-1]
        self.calls.append((method, dict(urllib.parse.parse_qsl(req.data.decode())), timeout))
        got = self.answers.get(method, {"ok": True, "result": True})
        if isinstance(got, BaseException):
            raise got
        body = json.dumps(got).encode()

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return body
        return Resp()


@pytest.fixture()
def api(monkeypatch):
    return _Api(monkeypatch)


def test_post_returns_the_message_number(api):
    api.answers["sendMessage"] = {"ok": True, "result": {"message_id": 42, "chat": {"id": 777}}}
    assert tgsend.post("<b>проверка</b>", [("↩️ Откатить сейчас", "set:fw:do:rollback:1"), ("Скрыть", "hd")]) == 42
    method, params, timeout = api.calls[0]
    assert method == "sendMessage" and params["chat_id"] == "777" and params["parse_mode"] == "HTML"
    assert json.loads(params["reply_markup"])["inline_keyboard"] == [
        [{"text": "↩️ Откатить сейчас", "callback_data": "set:fw:do:rollback:1"}],
        [{"text": "Скрыть", "callback_data": "hd"}]]
    assert timeout is not None and timeout <= 10, "запрос наружу — не дольше 10 с"


@pytest.mark.parametrize("answer", [urllib.error.URLError("нет сети"), {"ok": False, "description": "Forbidden"},
                                    {"ok": True, "result": "не сообщение"}], ids=["network", "refused", "odd"])
def test_post_is_zero_when_not_delivered(api, answer):
    api.answers["sendMessage"] = answer
    assert tgsend.post("x") == 0
    assert tgsend.send("x") is False


def test_send_keeps_saying_delivered(api):
    api.answers["sendMessage"] = {"ok": True, "result": {"message_id": 5}}
    assert tgsend.send("итог", [("Скрыть", "hd")]) is True


def test_post_without_a_token_or_admin_goes_nowhere(api, monkeypatch):
    monkeypatch.setattr(config, "BOT_TOKEN", "")
    assert tgsend.post("x") == 0
    monkeypatch.setattr(config, "BOT_TOKEN", "123:abc")
    monkeypatch.setattr(config, "ADMIN_ID", 0)
    assert tgsend.post("x") == 0
    assert api.calls == []


def test_there_is_no_edit_helper():
    """Сообщение о проверке входа не правится, а сменяется новым (правка
    беззвучна): помощник правки без вызывающих — мёртвый код."""
    assert not hasattr(tgsend, "edit")


def test_retire_deletes_the_message(api):
    assert tgsend.retire(42) is True
    assert [(m, p["message_id"]) for m, p, _t in api.calls] == [("deleteMessage", "42")]


def test_retire_drops_the_buttons_when_delete_is_refused(api):
    """Слишком старое сообщение не удалить — под ним хотя бы не остаётся кнопки
    отката к тому, чего уже нет."""
    api.answers["deleteMessage"] = {"ok": False, "description": "message can't be deleted"}
    assert tgsend.retire(42) is True
    (m1, _p1, _t1), (m2, p2, _t2) = api.calls
    assert (m1, m2) == ("deleteMessage", "editMessageReplyMarkup")
    assert p2["message_id"] == "42" and json.loads(p2["reply_markup"]) == {"inline_keyboard": []}
    assert "text" not in p2


def test_retire_when_neither_works_is_false_not_a_crash(api):
    api.answers["deleteMessage"] = urllib.error.URLError("нет сети")
    api.answers["editMessageReplyMarkup"] = urllib.error.URLError("нет сети")
    assert tgsend.retire(42) is False


def test_retire_of_nothing_goes_nowhere(api):
    assert tgsend.retire(0) is False and api.calls == []
