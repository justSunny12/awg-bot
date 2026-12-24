"""Экран после удавшегося действия в разделе профилей — над подставным агентом: блокировка и снятие, оба пресета —
«на месте»; продление (из карточки и из «Истекают»), снятие паузы, удаление — «след и новым». Цель не собралась
(профиль пропал в ту же секунду, отказ чтения) — главная, исход сказан; не собралась и главная — остаётся только
исход, кнопок исполненного действия нет; у исхода только всплывашкой след на месте нажатого — её слова. Итог пресета
на главной называет профиль, на экране правки — прежний. Занятые места для итога пресета читаются до действия, после
действия агент не читается; удаление устройств не читает вовсе — имена оставшихся называет ответ агента.

Цена ошибки: действие выполнено, а человек видит «Профиль не найден» или внутреннюю ошибку и повторяет его; кнопка
исполненного действия остаётся под следом.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Blocked
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Seat
from awgbot.agent.people import api as people_api
from awgbot.agent.people.model import Kept, Removed
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Credit, Extended, Resumed
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Flow, LimitSet, Usage
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, links, routers
from awgbot.bot.callbacks import BlockCB, ClientCB, PeriodCB, PresetCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import block, card, delete, edit, expiring, extend, listing, resume
from awgbot.bot.keyboards.profiles import extend as extend_kb
from awgbot.proto.types import Bytes, Moment, Page
from awgbot.render.profiles import edit as edit_words
from awgbot.render.textfmt.base import profile_link
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

UID, MID, P = 7, 500, 3
END = Moment("2027-09-15T12:00:00+05:00")
PROFILE = Profile(id=P, name="A", kind="owner", service=False, admin=False, state="active", participant=P,
                  device_limit=3, created_at="2026-09-01T12:00:00+05:00")
NIL = Flow(rx=Bytes(0), tx=Bytes(0))
USAGE = Usage(profile=P, limit=Bytes(0), bonus=Bytes(0), bonus_granted=False, month=NIL, period=NIL, rf_month=NIL,
              resets_at=Moment("2027-10-01T00:00:00+05:00"))
MARKUP = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="x", callback_data="x:x")]])


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


class Screens:
    """Сборщики целей и главной — заглушками: `fail` — цели, которые не собираются (отказ чтения), `main` —
    собирается ли главная; что собрали — по порядку."""

    def __init__(self) -> None:
        self.fail: set[str] = set()
        self.main = True
        self.built: list[str] = []

    def target(self, name: str, error: BaseException | None = None) -> Any:
        async def build(*_: Any, **__: Any) -> Any:
            if name in self.fail:
                raise error or RuntimeError(name)
            self.built.append(name)
            return name, MARKUP
        return build


@pytest.fixture
def screens(monkeypatch) -> Screens:
    got = Screens()
    from awgbot.proto.errors import RemoteError
    gone = RemoteError("failed", {"why": NO_PROFILE})
    monkeypatch.setattr(card, "parts", got.target("card", gone))
    monkeypatch.setattr(edit, "parts", got.target("edit", gone))
    monkeypatch.setattr(listing, "parts", got.target("list"))
    monkeypatch.setattr(expiring, "parts", got.target("expiring"))

    async def main(**_: Any) -> Any:
        if not got.main:
            return None
        got.built.append("main")
        return "main", MARKUP
    monkeypatch.setattr(home, "MAINS", {"admin": main})
    return got


async def _section(s) -> Any:
    users = s.agent.module("users", _narrow(users_api.Api, "get", "limit_put"))
    users.answer("get", PROFILE).answer("limit_put", PROFILE)
    s.agent.module("people", _narrow(people_api.Api, "block", "unblock", "remove")).answer(
        "block", Blocked(reasons=["admin_notified"], changed=True)).answer(
        "unblock", Blocked(reasons=[], changed=True)).answer("remove", Removed(done=True, kept=[], gone=[]))
    s.agent.module("blocks", _narrow(blocks_api.Api, "profile"))
    s.agent.module("subscription", _narrow(subscription_api.Api, "resume", "extend")).answer(
        "resume", Resumed(profile=P, days=0, end=END)).answer(
        "extend", Extended(end=END, credit=Credit(kind="month", before=0, after=0, cap=0, reason="none")))
    s.agent.module("devices", _narrow(devices_api.Api, "seats", "list")).answer(
        "seats", Seat(profile=P, used=1, limit=3, free=True)).answer("list", Page(items=()))
    s.agent.module("traffic", _narrow(traffic_api.Api, "month", "limit_profile_put")).answer(
        "month", USAGE).answer("limit_profile_put", LimitSet(limit=Bytes(0), opened=False))
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return users


async def _press(s, dp, data: str) -> None:
    """Кнопка действия экрана-диалога нажимается в живом диалоге: экран открыт (метка диалога — как у открытия)."""
    if data in OPENED:
        await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), OPENED[data], P)
    await dp.feed_update(s.bot, s.presses(UID, data, mid=MID))


HERE = {"block": BlockCB(target="cli", action="block", ref=P, kind="notified", days=0).pack(),
        "unblock": BlockCB(target="cli", action="unblock", ref=P, kind="all").pack(),
        "devs": PresetCB(kind="cli_devs", ref=P, val=5).pack(),
        "traffic": PresetCB(kind="cli_traffic", ref=P, val=50).pack()}
TARGET = {"block": "card", "unblock": "card", "devs": "edit", "traffic": "edit"}
ANEW = {"extend": PeriodCB(kind="month", ctx=extend_kb.EXTEND, ref=P, keep=1).pack(),
        "resume": ClientCB(action="resume_pause_yes", client_id=P).pack(),
        "delete": ClientCB(action="delete_yes", client_id=P).pack()}
ANEW_TARGET = {"extend": "card", "resume": "card", "delete": "list"}
OPENED = {HERE["devs"]: edit.DEVS, HERE["traffic"]: edit.TRAFFIC, ANEW["extend"]: extend_kb.EXTEND,
          ANEW["resume"]: resume.LIFT, HERE["block"]: block.BLOCK, HERE["unblock"]: block.UNBLOCK,
          ANEW["delete"]: delete.DELETE}


def _calls(s, name: str) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == name]


@pytest.mark.parametrize("place", list(HERE))
@pytest.mark.parametrize("built", ["target", "main", "nothing"])
async def test_in_place_the_target_then_the_main_then_only_the_outcome(sockdir, screens, place, built):
    async with entry(sockdir) as s:
        await _section(s)
        if built != "target":
            screens.fail.add(TARGET[place])
        screens.main = built != "nothing"
        await _press(s, routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db,
                                                show_main=s._show_main, gate=s.gate), HERE[place])
        edits = _calls(s, "editMessageText")
        answers = _calls(s, "answerCallbackQuery")
        assert len(answers) == 1 and not answers[0].show_alert
        said = answers[0].text if place in ("block", "unblock") else None
        assert said or place in ("devs", "traffic")
        if built == "nothing":
            # кнопок исполненного действия нет: нажатое гаснет, итог строкой — следом без кнопок
            gone = edits + _calls(s, "editMessageReplyMarkup")
            assert len(gone) == 1 and gone[0].reply_markup is None
            assert len(edits) == 1
        else:
            assert screens.built == [TARGET[place] if built == "target" else "main"]
            assert len(edits) == 1 and edits[0].text.endswith(screens.built[0])
            assert (edits[0].text != screens.built[0]) is (place in ("devs", "traffic"))     # итог первой строкой
        assert s.tg.names()[-1] == "answerCallbackQuery"


@pytest.mark.parametrize("place", list(ANEW))
@pytest.mark.parametrize("built", ["target", "main", "nothing"])
async def test_new_the_target_then_the_main_then_only_the_outcome(sockdir, screens, place, built):
    async with entry(sockdir) as s:
        await _section(s)
        if built != "target":
            screens.fail.add(ANEW_TARGET[place])
        screens.main = built != "nothing"
        await _press(s, routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db,
                                                show_main=s._show_main, gate=s.gate), ANEW[place])
        answers = _calls(s, "answerCallbackQuery")
        assert len(answers) == 1 and not answers[0].show_alert
        assert answers[0].text
        # следа нет: нажатое уведомление остаётся, без кнопок исполненного действия
        dims = _calls(s, "editMessageReplyMarkup")
        assert _calls(s, "editMessageText") == [] and len(dims) == 1 and dims[0].reply_markup is None
        sent = _calls(s, "sendMessage")
        if built == "nothing":
            assert sent == []
        else:
            want = ANEW_TARGET[place] if built == "target" else "main"
            assert [m.text for m in sent] == [want]


async def test_a_profile_gone_in_the_same_second_after_the_lift_is_the_main(sockdir, screens):
    """Карточку после снятия паузы собирает вид `cl`: профиля уже нет — вид отдаёт главную."""
    async with entry(sockdir) as s:
        users = await _section(s)
        users.reset("get").answer("get", PROFILE).refuse("get", "failed", {"why": NO_PROFILE})
        await _press(s, routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db,
                                                show_main=s._show_main, gate=s.gate), ANEW["resume"])
        assert [m.text for m in _calls(s, "sendMessage")] == ["main"] and screens.built == ["main"]
        assert _calls(s, "editMessageText") == [] and _calls(s, "editMessageReplyMarkup")[0].reply_markup is None


async def test_from_expiring_the_list_first_and_without_it_the_card(sockdir, screens, monkeypatch):
    """Список пуст — его сборщик говорит «экрана нет», цель — карточка; отказ чтения списка — главная, как у любой
    цели."""
    async def empty(*_: Any, **__: Any) -> None:
        return None

    async with entry(sockdir) as s:
        await _section(s)
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main,
                                     gate=s.gate)
        dialog = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        for _ in range(3):
            await dialog.update_data({extend.RETURN_TO: extend.EXPIRING})
            await _press(s, dp, ANEW["extend"])
            if screens.fail:
                monkeypatch.setattr(expiring, "parts", empty)
            screens.fail.add("expiring")
        assert [m.text for m in _calls(s, "sendMessage")] == ["expiring", "main", "card"]


async def test_the_seats_of_the_outcome_are_read_before_the_action(sockdir, screens):
    async with entry(sockdir) as s:
        await _section(s)
        await _press(s, routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db,
                                                show_main=s._show_main, gate=s.gate), HERE["devs"])
        ops = [op for op, _ in s.agent.actors if op in ("devices.seats", "users.limit_put")]
        assert ops == ["devices.seats", "users.limit_put"]


def _device(n: int, name: str) -> Device:
    return Device(id=n, profile=P, holder=None, name=name, address=f"192.0.2.{n}", iface="awg0", keyed=True,
                  gateway=False, foreign=False, handover=False, pair=None, twin_of=None, visible=True,
                  created_at=Moment("2026-09-01T12:00:00+05:00"))


@pytest.mark.parametrize("place", ["block", "unblock"])
async def test_a_lock_with_nothing_built_leaves_the_toast_words_as_a_trace(sockdir, screens, place):
    """Не собрались ни карточка, ни главная: на месте нажатого — след словами всплывашки без кнопок, а не погасшее
    сообщение со старым состоянием."""
    async with entry(sockdir) as s:
        await _section(s)
        screens.fail.add("card")
        screens.main = False
        await _press(s, routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db,
                                                show_main=s._show_main, gate=s.gate), HERE[place])
        said = _calls(s, "answerCallbackQuery")[0].text
        edits = _calls(s, "editMessageText")
        assert said and [(m.text, m.reply_markup) for m in edits] == [(said, None)]
        assert _calls(s, "editMessageReplyMarkup") == []


@pytest.mark.parametrize("place", ["devs", "traffic"])
@pytest.mark.parametrize("built", ["target", "main", "nothing"])
async def test_a_preset_outcome_names_the_profile_only_away_from_the_edit_screen(sockdir, screens, place, built):
    """Экран правки называет профиль шапкой — итог на нём прежний; на главной и в следе итог сам называет профиль
    ссылкой на его карточку."""
    async with entry(sockdir) as s:
        await _section(s)
        if built != "target":
            screens.fail.add("edit")
        screens.main = built != "nothing"
        await _press(s, routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db,
                                                show_main=s._show_main, gate=s.gate), HERE[place])
        who = profile_link(PROFILE.name, P, links.bot_name(s.port), admin=False)
        plain = (edit_words.devs_limit_note(3, 3, 1) if place == "devs"
                 else edit_words.traffic_limit_note(0, 50 * 1024 ** 3))
        named = (edit_words.devs_limit_note(3, 3, 1, who) if place == "devs"
                 else edit_words.traffic_limit_note(0, 50 * 1024 ** 3, who))
        assert "cl-" in who and who in named and who not in plain
        first = _calls(s, "editMessageText")[0].text.split("\n")[0]
        assert first == (plain if built == "target" else named)


async def test_a_partial_delete_names_the_kept_devices_from_the_answer(sockdir, screens):
    """Имена оставшихся — из ответа `people.remove`: устройства не читаются ни до действия, ни после. Список
    устройств здесь подложен с другими именами — прочти его бот, на экране было бы не то."""
    async with entry(sockdir) as s:
        await _section(s)
        fakes = {name: found for name, _, found in s.agent._modules}
        fakes["devices"].reset("list").answer("list", Page(items=(_device(1, "listed-one"), _device(2, "gone-two"))))
        fakes["people"].reset("remove").answer("remove", Removed(done=False, kept=[Kept(device=1, name="keep-one")],
                                                                 gone=[]))
        await _press(s, routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db,
                                                show_main=s._show_main, gate=s.gate), ANEW["delete"])
        ops = [op for op, _ in s.agent.actors]
        assert "people.remove" in ops and "devices.list" not in ops
        assert ops[ops.index("people.remove") + 1:] == []
        edits = _calls(s, "editMessageText")
        assert len(edits) == 1 and "keep-one" in edits[0].text
        assert "listed-one" not in edits[0].text and "gone-two" not in edits[0].text
        assert edits[0].reply_markup is not None and _calls(s, "answerCallbackQuery")[0].show_alert


async def test_a_partial_delete_keeps_the_order_of_the_answer(sockdir, screens):
    """Порядок оставшихся — свойство ответа (по номерам): бот выводит имена как пришли, сам не сортирует."""
    async with entry(sockdir) as s:
        await _section(s)
        fakes = {name: found for name, _, found in s.agent._modules}
        kept = [Kept(device=1, name="zeta-one"), Kept(device=2, name="alpha-two")]
        fakes["people"].reset("remove").answer("remove", Removed(done=False, kept=kept, gone=[]))
        await _press(s, routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db,
                                                show_main=s._show_main, gate=s.gate), ANEW["delete"])
        text = _calls(s, "editMessageText")[0].text
        assert 0 <= text.index("zeta-one") < text.index("alpha-two")


async def test_a_whole_delete_reads_no_devices(sockdir, screens):
    """Удачное удаление называет только профиль и число снятых: устройства не читаются вовсе."""
    async with entry(sockdir) as s:
        await _section(s)
        await _press(s, routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db,
                                                show_main=s._show_main, gate=s.gate), ANEW["delete"])
        ops = [op for op, _ in s.agent.actors]
        assert "devices.list" not in ops and ops[-2:] == ["users.get", "people.remove"]
        assert [m.text for m in _calls(s, "sendMessage")] == ["list"]
