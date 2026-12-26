"""Обещание перезапуска (`bot/restart.py`): «вернётся через несколько секунд» исполняется на возврате агента.

Цена ошибки: обещание никто не исполняет — человек остаётся с мёртвым сообщением без кнопок, пока сам не пришлёт
/start; не одноразовое — каждый следующий возврат агента переписывает давно исполненное сообщение; удалённое
сообщение роняет исполнение — человек без меню; главная, прочитанная от имени адаптера, — показ мимо прав
человека.
"""
from __future__ import annotations

from aiogram.methods import EditMessageText

from awgbot.bot import restart
from awgbot.bot.place import Place
from awgbot.bot.store import nav, open_store
from awgbot.render import chat as words
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._live import Rig, bot, db, msg, pace, who  # noqa: F401 — фикстура db
from tests5.kit.tg import Tg, bad, net, ok, retry


class Panel:
    def __init__(self, rig: Rig | None = None) -> None:
        self.calls: list[int] = []
        self.rig = rig

    async def __call__(self, bot, place):
        if self.rig is not None:
            await self.rig.read()
        self.calls.append(place.chat)


def _tg() -> Tg:
    return Tg().on("editMessageText", ok(msg(4242)))


async def test_the_promise_becomes_the_report_and_the_main_screen_follows(db):
    tg, panel = _tg(), Panel()
    await restart.promise(db, 77, 4242)
    assert await restart.fulfil(bot(tg), db, panel, pace=pace()) == 77
    assert tg.names() == ["editMessageText"]
    edit = tg.sent[0]
    assert isinstance(edit, EditMessageText)
    assert (edit.chat_id, edit.message_id, edit.text, edit.reply_markup) == (77, 4242, words.BOT_RESTARTED, None)
    assert panel.calls == [77]


async def test_the_promise_is_kept_once(db):
    tg, panel = _tg(), Panel()
    await restart.promise(db, 77, 4242)
    await restart.fulfil(bot(tg), db, panel, pace=pace())
    assert await restart.fulfil(bot(tg), db, panel, pace=pace()) is None
    assert len(tg.sent) == 1 and panel.calls == [77]


async def test_without_a_promise_nothing_happens(db):
    tg, panel = Tg(), Panel()
    assert await restart.fulfil(bot(tg), db, panel, pace=pace()) is None
    assert tg.sent == [] and panel.calls == []


async def test_a_lost_message_still_brings_the_main_screen(db):
    tg, panel = Tg().on("editMessageText", bad("Bad Request: message to edit not found")), Panel()
    await restart.promise(db, 77, 4242)
    await restart.fulfil(bot(tg), db, panel, pace=pace())
    assert panel.calls == [77]


async def test_the_last_promise_wins_and_the_earlier_message_is_untouched(db):
    tg, panel = _tg(), Panel()
    await restart.promise(db, 77, 100)
    await restart.promise(db, 78, 200)
    await restart.fulfil(bot(tg), db, panel, pace=pace())
    assert [(m.chat_id, m.message_id) for m in tg.sent] == [(78, 200)] and panel.calls == [78]


async def test_the_promise_survives_a_new_bot_process(tmp_path):
    first = open_store(tmp_path)
    await restart.promise(first, 77, 4242)
    first.close()
    second = open_store(tmp_path)
    try:
        panel = Panel()
        await restart.fulfil(bot(_tg()), second, panel, pace=pace())
        assert panel.calls == [77]
    finally:
        second.close()


async def test_the_main_screen_is_read_on_behalf_of_the_chat(db, sockdir):
    rig = Rig(sockdir)
    rig.identity.answer_with("get", who)
    panel = Panel(rig)
    await restart.promise(db, 77, 4242)
    async with rig:
        await restart.fulfil(bot(_tg()), db, panel, pace=pace())
    assert rig.by("identity.get") == ["telegram:77"]


async def test_a_refused_edit_is_not_waited_for_and_the_main_screen_follows(db):
    for refusal in (retry(5), net(connect=True)):
        tg, panel, p = Tg().on("editMessageText", refusal), Panel(), pace()
        await restart.promise(db, 77, 4242)
        assert await restart.fulfil(bot(tg), db, panel, pace=p) == 77
        assert tg.names() == ["editMessageText"], "правка обещания не повторяется"
        assert p.clock() < 5, "паузу 429 не ждём"
        assert panel.calls == [77]


async def test_the_report_is_no_longer_the_live_menu_when_the_main_screen_comes(db):
    """Главная новым сообщением удаляет прежнее живое меню: отчёт на его месте пропал бы сразу после правки."""
    nav.set_live(db, Place(77), 4242)
    seen: list[object] = []

    async def panel(_bot, place):
        seen.append(nav.live(db, place))
    await restart.promise(db, 77, 4242)
    await restart.fulfil(bot(_tg()), db, panel, pace=pace())
    assert seen == [None]
