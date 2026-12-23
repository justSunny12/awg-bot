"""Адреса строк: только привязки Telegram, писавшие своему боту; администратор — держателем роли, участник —
своими привязками; предъявивший код администратора уведомления о себе не получает; отказ чтения — `None`, не
исход; всё — от имени адаптера одной пачкой."""
from __future__ import annotations

import json
import logging
from dataclasses import replace

from awgbot.bot.events import rcpt
from awgbot.bot.place import Place
from awgbot.proto.eventq import To
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot.events._queue import Rig, admin, binding, line


def test_chats_are_own_bot_telegram_bindings_only():
    who = admin()
    who.bindings.extend([binding(77), binding(78, seen_by="telegram:1"), binding(79, seen_by=None),
                         binding(80, provider="email"), binding(77)])
    assert rcpt.chats(who, 4242) == (77,)
    assert rcpt.chats(None, 4242) == ()


def test_telegram_bindings_that_wrote_to_another_bot_only_are_unknown_not_empty():
    other = admin()
    other.bindings.extend([binding(78, seen_by="telegram:1"), binding(79, seen_by=None)])
    assert rcpt.chats(other, 4242) is None, "токен сменился: человек ещё напишет новому боту"
    mail = admin()
    mail.bindings.append(binding(80, provider="cli"))
    assert rcpt.chats(mail, 4242) == (), "привязок Telegram нет — адресовать некого"


async def test_a_refused_read_is_logged_once_per_value_until_it_reads(sockdir, tmp_path, caplog):
    rig = Rig(sockdir, tmp_path)
    rig.identity.refuse("get", "failed", {"why": "participant"})
    said: set = set()
    async with rig as r:
        with caplog.at_level(logging.INFO, logger="awgbot.bot.events"):
            for _ in range(3):
                await rcpt.resolve(r.link, [To(role="user", participant=5)], 4242, said)
            assert caplog.text.count("не прочитан") == 1
            r.identity.reset("get").answer("get", admin(90, n=5))
            await rcpt.resolve(r.link, [To(role="user", participant=5)], 4242, said)
            assert said == set(), "прочитан — отказ снова назовётся"


async def test_resolve_reads_the_admin_and_the_participants_by_the_adapter_in_one_batch(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    rig.identity.answer("admin", admin(77, 78)).answer("get", admin(90, n=5))
    async with rig as r:
        found = await rcpt.resolve(r.link, [To(role="admin"), To(role="user", participant=5), To(role="admin"),
                                            To(role="holder")], 4242)
        assert found == {("admin", None): (77, 78), ("user", 5): (90,), ("holder", None): ()}
        assert r.by("identity.admin") == ["adapter:telegram"] and r.by("identity.get") == ["adapter:telegram"]
        assert r.agent.batches == [2]


async def test_a_refused_read_leaves_the_addressee_unknown(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    rig.identity.refuse("get", "failed", {"why": "participant"})
    async with rig as r:
        found = await rcpt.resolve(r.link, [To(role="user", participant=5), To(role="admin")], 4242)
        assert found == {("user", 5): None, ("admin", None): (77,)}


async def test_chats_of_the_admin_are_all_his_telegram_bindings(sockdir, tmp_path):
    who = admin(77)
    who.bindings.extend([binding(78, seen_by="telegram:1"), binding(79, seen_by=None), binding(80, provider="cli")])
    rig = Rig(sockdir, tmp_path)
    rig.identity.reset("admin").answer("admin", who)
    async with rig as r:
        assert await rcpt.admins(r.link) == {77, 78, 79}
        assert r.by("identity.admin") == ["adapter:telegram"]


async def test_no_admin_is_an_empty_answer_and_a_refusal_is_not_an_answer(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    rig.identity.reset("admin").answer("admin", None)
    async with rig as r:
        assert await rcpt.admins(r.link) == frozenset()
        r.identity.reset("admin").refuse("admin", "failed")
        assert await rcpt.admins(r.link) is None


def test_the_account_that_presented_the_admin_code_is_skipped():
    found = {("admin", None): (77, 78)}
    e = line(1, kind="evt_service_admin_access_changed",
             fields={"account": {"provider": "telegram", "subject": "78", "name": "A", "handle": ""}})
    assert rcpt.addresses(e, found) == (77,)
    other = replace(e, kind="evt_test_ping")
    assert rcpt.addresses(other, found) == (77, 78)
    broken = replace(e, fields=json.dumps({"account": "x"}))
    assert rcpt.addresses(broken, found) == (77, 78)
    assert rcpt.addresses(line(2, participant=9, role="user"), found) is None


async def test_places_of_people_follow_the_rule_of_events(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    stale = admin()
    stale.bindings.append(binding(78, seen_by="telegram:1"))
    rig.identity.answer_with("get", lambda participant: {5: admin(90, 91, n=5), 6: stale}[participant])
    async with rig as r:
        assert await rcpt.places(r.link, [5, 6, 5], 4242) == {5: (Place(90), Place(91)), 6: None}
        assert {a for op, a in r.agent.actors if op == "identity.get"} == {"adapter:telegram"}
