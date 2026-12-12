"""Уведомления шлюза, которые ждут прочтения (поле снимка `attn`, событие
`notices_unread`): шлюз шлёт поле, пока своего канала у него нет — администратор ещё не открыл диалог с ботом или бот
не работает; число — из снимка; событие — один раз на число, снятие — когда очередь опустела.

Цена ошибки: шлюз молча копит уведомления, о которых администратор не узнает; одно и то же напоминание — на каждом
снимке.
"""
from __future__ import annotations

from ._make import ADAPTERS, Sess


def _notices(w):
    return w.events("slots").of("evt_gateway_notices_unread")


def _session(w):
    w.usable_slot(1)
    return Sess(w, 1)


def test_unread_notices_of_a_gateway_with_its_bot_are_said_once_with_the_count(w):
    s = _session(w)
    s.snap(adapters=ADAPTERS, attn=3)
    s.settle()
    s.delta(egress_ok=True)
    s.settle()
    assert w.slots.channel(1).attn == 3
    assert [e.fields for e in _notices(w)] == [{"slot": {"id": 1, "name": "Pi1"}, "count": 3}], "напоминание не одно"


def test_a_grown_count_is_not_said_again_and_the_card_shows_the_fresh_number(w):
    """Напоминание — одно на ожидание (число стало больше нуля): рост числа второго события не даёт — иначе
    каждое новое уведомление на шлюзе будило бы администратора сервера; свежее число видно чтением канала."""
    s = _session(w)
    s.snap(adapters=ADAPTERS, attn=3)
    s.delta(attn=5)
    s.settle()
    assert [e.fields["count"] for e in _notices(w)] == [3], "рост числа непрочитанных сказан вторым событием"
    assert w.slots.channel(1).attn == 5


def test_the_reminder_is_said_anew_after_the_field_was_gone(w):
    """Поле пропало (диалог открыли) и появилось снова — это новое ожидание: напоминание говорится заново."""
    s = _session(w)
    s.snap(adapters=ADAPTERS, attn=3)
    s.delta(attn=None)
    s.delta(attn=2)
    s.settle()
    assert [e.fields["count"] for e in _notices(w)] == [3, 2]


def test_the_field_gone_withdraws_the_reminder(w):
    """Администратор открыл диалог — шлюз перестал слать поле: напоминание снимается, число пропадает."""
    s = _session(w)
    s.snap(adapters=ADAPTERS, attn=3)
    s.delta(attn=None)
    s.settle()
    assert w.slots.channel(1).attn is None
    assert "gateway_unread:1" in [t for t, _ in w.events("slots").withdrawn]


def test_a_gateway_whose_bot_does_not_work_has_its_count_too(w):
    """Бот шлюза не работает (адаптера в снимке нет): уведомления ждут его так же, как до «Запустить», — число
    берётся, событие одно."""
    s = _session(w)
    s.snap(adapters=[], attn=3)
    s.settle()
    assert w.slots.channel(1).attn == 3, "ждущие уведомления шлюза с неработающим ботом не показаны"
    got = _notices(w)
    assert len(got) == 1 and got[0].fields.get("down") is True, "совет «нажми Запустить» там, где бот не работает"


def test_the_words_of_a_bot_that_does_not_work_ask_for_a_new_token():
    from awgbot.render.gateway.server import notices_unread, notices_unread_line
    assert "Запустить" in notices_unread("gw1", 3) and "токен" not in notices_unread("gw1", 3)
    assert "новый токен" in notices_unread("gw1", 3, True) and "Запустить" not in notices_unread("gw1", 3, True)
    assert "новый токен" in notices_unread_line(1, True)


def test_a_count_out_of_range_is_dropped(w):
    s = _session(w)
    s.raw("snap", {"agent_version": "5.0.0", "rev": 1, "adapters": ADAPTERS, "attn": 1000})
    s.settle()
    assert w.slots.channel(1).attn is None
    assert _notices(w) == []


def test_zero_is_not_a_reminder(w):
    """Ноль не выводится: `Channel.attn` — от единицы, события нет."""
    s = _session(w)
    s.snap(adapters=ADAPTERS, attn=0)
    s.settle()
    assert w.slots.channel(1).attn is None
    assert _notices(w) == []
