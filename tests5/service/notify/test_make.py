"""Самопроверка обвязки тестов модулей доставки (`_make.py`): подставной `identity`, порты, сеть почты.

Цена ошибки: правило «диалог открыт» проверяется на участнике, которого подставной `identity` отдаёт не
по договору (не та отметка), и тест зелёный по ошибке обвязки.
"""
from __future__ import annotations

import pytest

from . import _make


def test_people_answer_by_the_contract_of_identity():
    people = _make.People()
    admin = people.add(_make.participant(1, _make.ADAPTER, None, roles=("admin",)), admin=True)
    user = people.add(_make.participant(5, _make.OTHER_ADAPTER))
    assert people.fake.admin() == admin and people.fake.get(5) == user
    assert [b.seen_by for b in admin.bindings] == [_make.ADAPTER, None]
    assert admin.bindings[1].seen_at is None and admin.chat == admin.bindings[0]
    assert people.fake.of_binding("telegram", user.bindings[0].subject) == user
    assert people.fake.peer_admin() is None


def test_a_participant_without_bindings_has_no_chat():
    p = _make.participant(3)
    assert p.bindings == [] and p.chat is None


def test_the_fake_net_records_and_fails_on_word():
    from awgbot.agent.notify.mail._net import NetError
    net = _make.FakeNet()
    net.send("DRAFT", "", "s", "b", [("f", b"DUMMY")])
    net.fail = _make.NetFail("login", "DUMMY")
    with pytest.raises(NetError) as e:
        net.check("DRAFT")
    assert (e.value.why, e.value.said) == ("login", "DUMMY")
    assert net.ops() == ["send", "check"] and net.sent()[0]["files"] == (("f", b"DUMMY"),)
    net.fail = None
    net.letters = [("a", "x@example.org"), ("b", "y@example.org")]
    assert net.unread("DRAFT", 1) == [("a", "x@example.org")]
    assert net.unread("DRAFT", 5) == [("b", "y@example.org")]


def test_the_ports_answer_by_the_word_of_the_test():
    p, d = _make.Presence(own=False, absent=True), _make.Dialog(None)
    mail, out = _make.Letters(ok=False), _make.Egress(ready=False)
    assert (p.own(), p.absent(), d.adapter()) == (False, True, None)
    assert (mail.alert("t", "", True), out.ready()) == (False, False)
    assert mail.sent == [("t", "", True)] and out.asked == 1


def test_the_fake_net_and_words_keep_to_the_protocols_of_the_module():
    """Подставные сеть и слова — по протоколам `_net.Net` и `_words.Words`: иначе модуль позвал бы то, чего у
    настоящих нет, а тест остался бы зелёным."""
    import inspect

    from awgbot.agent.notify.mail import _net, _words
    for fake_cls, proto in ((_make.FakeNet, _net.Net), (_make.FakeWords, _words.Words)):
        for name, fn in vars(proto).items():
            if name.startswith("_") or not callable(fn):
                continue
            mine = getattr(fake_cls, name, None)
            assert mine is not None, f"{fake_cls.__name__}: нет {name}"
            assert list(inspect.signature(mine).parameters) == list(inspect.signature(fn).parameters), \
                f"{fake_cls.__name__}.{name}: подпись не по протоколу"
