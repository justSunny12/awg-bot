"""Личный список адресов профиля: разрешение, разбор, запретные домены, потолок, досев, удаление и очистка.

Цена ошибки: профиль без разрешения копит список через устаревшую кнопку (намеренное изменение — теперь
отказывает сервер); домен сервера или почты в списке уводит канал управления через шлюз и обрывает его;
сверх потолка список растёт без предела и роняет резолвер; досев ждёт резолвер дольше 10 с и чат «висит».
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import World


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def _allowed(make, **kw) -> tuple[World, int]:
    w = make(**kw)
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    return w, p


@pytest.mark.parametrize("op", ["add", "remove", "clear"])
def test_a_profile_without_a_grant_cannot_edit_its_list(w, op):
    """Намеренное изменение №2: раньше держал только экран."""
    w.admin(1)
    p = w.user(700)
    with w.as_(700), pytest.raises(ApiError) as e:
        if op == "add":
            w.rt.domains_add(p, ["example.org"])
        elif op == "remove":
            w.rt.domain_remove(p, "example.org")
        else:
            w.rt.domains_clear(p)
    assert _why(e) == ("failed", "not_allowed")
    assert w.rt.domains(p) == []


def test_added_domains_go_in_order_and_are_routed_now_or_later(make):
    w, p = _allowed(make)
    w.web.dns = {"news.example.org": ["203.0.113.5"]}
    with w.as_(700):
        got = w.rt.domains_add(p, ["news.example.org", "shop.example.net"])
    assert got.added == ["news.example.org", "shop.example.net"] and got.refused == []
    assert got.routed_now + got.routed_later == 2
    assert w.rt.domains(p) == ["news.example.org", "shop.example.net"]


def test_one_entry_may_carry_several_addresses(make):
    w, p = _allowed(make)
    with w.as_(700):
        got = w.rt.domains_add(p, ["a.example.org, b.example.org c.example.org"])
    assert sorted(got.added) == ["a.example.org", "b.example.org", "c.example.org"]


def test_a_duplicate_and_a_bare_ip_are_refused_by_record(make):
    w, p = _allowed(make)
    with w.as_(700):
        w.rt.domains_add(p, ["news.example.org"])
        got = w.rt.domains_add(p, ["news.example.org", "198.51.100.7"])
    assert got.added == []
    assert {(r.entry, r.why) for r in got.refused} == {("news.example.org", "duplicate"), ("198.51.100.7", "ip")}


@pytest.mark.parametrize("entry", ["vpn.example.org", "mail.example.com", "blocked.example.org"])
def test_the_server_the_mail_and_the_denylist_are_reserved(make, entry):
    from awgbot.agent.notify.mail.model import Box
    w, p = _allowed(make, settings={"app.routing.denylist": ["blocked.example.org"]})
    w.mail.reset("box").answer("box", Box(login="bot@example.com", imap_host="mail.example.com", imap_port=993,
                                          smtp_host="mail.example.com", smtp_port=465))
    with w.as_(700):
        got = w.rt.domains_add(p, [entry])
    assert got.added == [] and [(r.entry, r.why) for r in got.refused] == [(entry, "reserved")], \
        "домен сервера, почты или запрета попал в список"


def test_a_name_longer_than_a_domain_is_refused(make):
    w, p = _allowed(make)
    name = ".".join(["a" * 60] * 4) + ".example.org"                 # метки годные, имя длиннее 253
    with w.as_(700):
        got = w.rt.domains_add(p, [name])
    assert got.added == [] and [r.why for r in got.refused] == ["too_long"]


def test_a_label_longer_than_63_is_chars(make):
    """Как в 4.2.0: метка длиннее 63 знаков — «недопустимые символы» (`chars`), не длина имени."""
    w, p = _allowed(make)
    with w.as_(700):
        got = w.rt.domains_add(p, ["a" * 64 + ".example.org"])
    assert got.added == [] and [r.why for r in got.refused] == ["chars"]


def test_over_the_limit_is_counted_not_written(make):
    w, p = _allowed(make, settings={"app.routing.user_domains_max": 2})
    with w.as_(700):
        got = w.rt.domains_add(p, ["a.example.org", "b.example.org", "c.example.org"])
    assert (got.added, got.over_limit, got.limit) == (["a.example.org", "b.example.org"], 1, 2)
    assert len(w.rt.domains(p)) == 2


def test_the_preseed_asks_the_own_resolver(make):
    w, p = _allowed(make, settings={"app.routing.enabled": True})
    w.web.dns = {"news.example.org": ["203.0.113.5"]}
    with w.as_(700):
        got = w.rt.domains_add(p, ["news.example.org"])
    assert ("192.0.2.1", "news.example.org") in w.web.asked, "досев спрашивал не свой резолвер"
    assert got.routed_now == 1


def test_remove_answers_whether_it_was_there(make):
    w, p = _allowed(make)
    with w.as_(700):
        w.rt.domains_add(p, ["a.example.org", "b.example.org"])
        assert w.rt.domain_remove(p, "a.example.org") is True
        assert w.rt.domain_remove(p, "a.example.org") is False
    assert w.rt.domains(p) == ["b.example.org"]


def test_clear_answers_how_many_went(make):
    w, p = _allowed(make)
    with w.as_(700):
        w.rt.domains_add(p, ["a.example.org", "b.example.org"])
        assert w.rt.domains_clear(p) == 2
        assert w.rt.domains_clear(p) == 0
    assert w.rt.domains(p) == []


def test_the_list_reaches_the_resolver_of_the_host(make):
    w, p = _allowed(make, settings={"app.routing.enabled": True})
    w.dev(p, as_=700)
    with w.as_(700):
        w.rt.domains_add(p, ["news.example.org"])
    w.tick("routing.sync")
    listed = {d for domains in w.route.domains.values() for d in domains}
    assert "news.example.org" in listed, "личный список не дошёл до резолвера хоста"
