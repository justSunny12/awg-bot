"""`tools/host_word.py`: ответ установщика на вопрос об адресе сервера проверяется той же проверкой, что у
настройки `app.network.server_host`, и только по форме — имя не разрешается.

Цена ошибки: установщик принимает адрес, который бот отверг бы, и первая же ссылка уходит в никуда; или отвергает
имя, на которое DNS ещё не смотрит, и человеку не поставить конфигурации по имени с первой минуты.
"""
from __future__ import annotations

import socket

import pytest

from awgbot.agent.configs.hosts import server_host_check
from awgbot.agent.configs.model import SERVER_HOST
from awgbot.agent.settings import _parse
from awgbot.proto.errors import ApiError
from tools import host_word

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("word", ["203.0.113.7", "vpn.example.org", "a-b.example.org"])
def test_a_word_in_form_is_taken_as_is(capsys, word):
    assert host_word.main([word]) == 0
    assert capsys.readouterr().out.strip() == word


@pytest.mark.parametrize("word", ["", "10.8.1.300", "bad_name!", "localhost", "vpn..example.org", "2001:db8::1",
                                  "::ffff:192.0.2.1"])
def test_a_word_out_of_form_is_refused_with_a_reason(capsys, word):
    assert host_word.main([word]) == 1
    assert capsys.readouterr().out.strip(), "отказ без причины"


@pytest.mark.parametrize("word", ["", "10.8.1.300", "bad_name!", "localhost", "203.0.113.7", "vpn.example.org",
                                  "x" * 300, "2001:db8::1", "fe80::1%eth0"])
def test_the_verdict_is_that_of_the_setting(word):
    try:
        server_host_check(word)
        setting = True
    except ApiError:
        setting = False
    assert host_word.check(word)[0] is setting


def test_each_reason_of_the_setting_has_its_own_words():
    said = {host_word.check(w)[1] for w in ("", "10.8.1.300", "bad_name!", "a" * 250 + ".org")}
    assert len(said) == 4, said


def test_a_name_is_not_resolved(monkeypatch, capsys):
    def _no(*_a, **_k):
        raise AssertionError("имя разрешается")
    monkeypatch.setattr(socket, "getaddrinfo", _no)
    monkeypatch.setattr(socket, "gethostbyname", _no)
    assert host_word.main(["not-yet-pointed.example.org"]) == 0


@pytest.mark.parametrize("argv", [[], ["a", "b"]])
def test_a_call_out_of_form_is_code_2(capsys, argv):
    assert host_word.main(argv) == 2
    assert capsys.readouterr().out == ""


def test_ipv6_is_refused_with_its_own_words():
    good, said = host_word.check("2001:db8::1")
    assert not good and said not in set(host_word.WHY.values()), said


@pytest.mark.parametrize("word", ["a" * 249 + ".org", "a" * 250 + ".org", "x" * 300, "203.0.113.7", "",
                                  "2001:db8::1"], ids=["at-limit", "over-limit", "long-not-a-name", "ip", "empty",
                                                       "ipv6"])
def test_the_verdict_is_that_of_the_whole_path_of_the_setting(word):
    """Разбор по объявлению (предел длины, форма), затем проверка модуля конфигураций — как у `set` и сверки файла."""
    try:
        _parse.parse(SERVER_HOST, word)
        server_host_check(word)
        setting = True
    except (_parse.Bad, ApiError):
        setting = False
    assert host_word.check(word)[0] is setting
