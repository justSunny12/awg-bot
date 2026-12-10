"""Доставка событий агента в ленту стенда экранов: цикл процесса после шага, ровно один раз; шаг без событий — без
лишних строк; сравнение эталона потоками по чатам.

Цена ошибки: эталон с уведомлением другому человеку проходит без уведомления (стенд его не доставил) или с двумя;
стенд подменяет доставку своей и не ловит отказ цикла; сравнение по чатам прячет пропавшую строку или перестановку
строк внутри чата.
"""
from __future__ import annotations

from tests5.bot.screens import test_client_main, test_profiles_list
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit.shots import run, stand
from tests5.bot.screens.kit.world import ADMIN


def _shot(module, sid):
    return next(s for s in module.SHOTS if s.id == sid)


async def test_a_notification_of_the_step_lands_in_its_tape_exactly_once(tmp_path, monkeypatch, sockdir):
    shot = _shot(test_client_main, "cl.start.activate")
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        rec = await run(shot, s)
        to_admin = [c for c in rec.calls if c.head.endswith("→ чат админ")]
        assert len(to_admin) == 1 and to_admin[0].head.startswith("+ send")
        before = len(s.bot.tg.calls)
        assert await s.bot.deliver() == 0
        assert len(s.bot.tg.calls) == before
        # в чате администратора бывают и уведомления шагов старта роли (предложение своего резолвера):
        # считается копия уведомления шага
        assert len([m for m in s.bot.tg.chats[ADMIN].values() if m["mine"] and m["text"] == to_admin[0].body]) == 1


async def test_a_step_without_events_adds_no_lines(tmp_path, monkeypatch, sockdir):
    shot = _shot(test_profiles_list, "adm.clients")
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        rec = await run(shot, s)
        assert [c.head for c in rec.calls] == ["~ (пустой ответ)", "= edit #1"]
        assert await s.bot.deliver() == 0


HEAD = "### cl.x — x\n> press m:x\n"
EDIT = "= edit #1\nэкран\n  [A | a]\n"
NOTE = "+ send #1 → чат админ\nуведомление\n  [Скрыть | hd]\n"
ANSWER = "~ (пустой ответ)\n"


def test_chats_are_compared_as_streams_and_their_mutual_order_is_free():
    assert catalog.same(HEAD + NOTE + ANSWER + EDIT, HEAD + ANSWER + EDIT + NOTE)
    assert catalog.same(HEAD + ANSWER + NOTE + EDIT, HEAD + ANSWER + EDIT + NOTE)


def test_order_inside_a_chat_and_lost_lines_still_fail():
    assert not catalog.same(HEAD + ANSWER + EDIT + NOTE, HEAD + EDIT + ANSWER + NOTE)
    assert not catalog.same(HEAD + ANSWER + EDIT + NOTE, HEAD + ANSWER + EDIT)
    assert not catalog.same(HEAD + ANSWER + EDIT + NOTE, HEAD + ANSWER + EDIT + NOTE + NOTE)
    assert not catalog.same(HEAD + ANSWER + EDIT, HEAD.replace("m:x", "m:y") + ANSWER + EDIT)
    assert not catalog.same(HEAD + ANSWER + EDIT + NOTE, HEAD + ANSWER + EDIT + NOTE.replace("уведомление", "иное"))
