"""«🔧 Сервис»: пояс показа действует сразу и на этом же экране; сдвиг, написанный как удобно, уходит словом ключа; кнопки
переезда и ключей линка — по стадии и по шлюзам; перезапуск AWG — один на одно «да», с причиной отказа службы хоста;
перезапуск бота — обещание до приказа, снятое при отказе.

Цена ошибки: администратор выбрал пояс, а даты и расписания до перезапуска бота — в прежнем; двойное касание «да» второй
раз рвёт соединения всех пользователей; отказ перезапуска бота оставил обещание, и следующий же возврат агента объявил
перезапуск, которого не было; «не перезапущен», когда AWG, может быть, перезапущен.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import replace

import pytest

from awgbot.agent.migration.model import MigrationState
from awgbot.agent.settings.model import Zone
from awgbot.bot.callbacks import SetCB
from awgbot.bot.store import meta
from awgbot.proto.errors import ApiError
from awgbot.render.settings import service as words
from awgbot.render.textfmt.atoms import toast_cap
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import HOST_ZONE, MEASURED, MID, NOT_MOVING, UID, stand

TZ = "app.timezone"
OPEN = SetCB(sec="svc")
PICK, EDIT = SetCB(sec="svc", act="pick", key=TZ), SetCB(sec="svc", act="edit", key=TZ)
HOST_FAILED = {"via": "core", "code": "failed", "detail": "awg-quick: <iface> down"}


def _do(key: str) -> SetCB:
    return SetCB(sec="svc", act="do", key=key)


def _zone_of(h):
    """Пояс по записанному ключу, как его называет агент: пусто — пояс сервера."""
    def zone() -> Zone:
        word = h.stored.get(TZ, "")
        return Zone(name=word, source="conf", host="Etc/UTC") if word else HOST_ZONE
    return zone


async def test_a_picked_zone_is_written_and_the_same_screen_is_already_in_it(sockdir):
    async with stand(sockdir) as h:
        h.settings.reset("zone").answer_with("zone", _zone_of(h))
        await h.press(OPEN)
        await h.press(PICK)
        assert "+3" in h.shown and "set:svc:pick:app.timezone:UTC+3" in _card.datas(h.shown) and h.written == []
        await h.press(SetCB(sec="svc", act="pick", key=TZ, val="UTC+3"))
        assert h.written == [(TZ, "UTC+3")] and h.answers[-1] == (words.zone_said("", "UTC+3"), False)
        assert words.zone("UTC+3", "UTC") in h.shown and await h.s.db.run(meta.zone) == "UTC+3"
        await h.press(OPEN)                                 # память входа сброшена: следующее нажатие — в новом поясе
        assert words.zone("UTC+3", "UTC") in h.shown


async def test_the_server_zone_writes_an_empty_key(sockdir):
    async with stand(sockdir, **{TZ: "UTC+5"}) as h:
        h.settings.reset("zone").answer_with("zone", _zone_of(h))
        await h.press(SetCB(sec="svc", act="pick", key=TZ, val="none"))
        assert h.written == [(TZ, "")] and h.answers[-1] == (words.ZONE_TO_SERVER, False)


async def test_a_zone_that_is_not_offered_is_a_stale_button(sockdir):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec="svc", act="pick", key=TZ, val="UTC+9"))
        assert h.written == [] and h.answers[-1][1]


async def test_a_zone_not_read_after_the_write_leaves_the_screen_in_the_old_one(sockdir):
    """Запись состоялась: отказом её не называют, экран — в прежнем поясе."""
    async with stand(sockdir) as h:
        h.settings.reset("zone").refuse("zone", "failed", {"why": "DUMMY"}).answer_with("zone", _zone_of(h))
        await h.press(SetCB(sec="svc", act="pick", key=TZ, val="UTC+4"))
        assert h.written == [(TZ, "UTC+4")] and h.answers[-1] == (words.zone_said("", "UTC+4"), False)
        assert words.zone("UTC", "UTC") in h.shown and await h.s.db.run(meta.zone) is None


@pytest.mark.parametrize("said,word", [("+3", "UTC+3"), ("3", "UTC+3"), ("-3:30", "UTC-3:30"), ("−4", "UTC-4"),
                                       ("utc+3", "UTC+3"), ("UTC+3", "UTC+3"), ("Europe/Berlin", "Europe/Berlin")])
async def test_a_typed_offset_goes_as_the_word_of_the_key_and_a_name_as_is(sockdir, said, word):
    async with stand(sockdir) as h:
        h.settings.reset("zone").answer_with("zone", _zone_of(h))
        await h.press(EDIT)
        assert "Europe/Berlin" in h.shown and await h.waiting()
        await h.say(said)
        assert h.written == [(TZ, word)] and not await h.waiting()


async def test_a_zone_the_agent_does_not_know_is_asked_again(sockdir):
    async with stand(sockdir) as h:
        await h.press(EDIT)
        h.settings.reset("set").refuse("set", "invalid", {"why": "format"})
        await h.say("Mars/Base")
        assert words.NO_SUCH_ZONE in h.shown and await h.waiting()


async def test_an_unrecognised_key_is_said_on_top_and_escaped(sockdir):
    async with stand(sockdir) as h:
        h.settings.reset("zone").answer("zone", Zone(name="Etc/UTC", source="conf_bad", host="Etc/UTC", bad="<b>Moskva"))
        await h.press(OPEN)
        assert "&lt;b&gt;Moskva" in h.shown and "<b>Moskva" not in h.shown and words.AS_SERVER in h.shown


@pytest.mark.parametrize("stage,buttons", [("off", set()), ("preparing", set()), ("prepared", {"start"}),
                                           ("running", {"finish", "cancel", "pending"})])
async def test_the_move_buttons_follow_its_stage(sockdir, stage, buttons):
    async with stand(sockdir) as h:
        h.modules["migration"].reset("state").answer("state", MigrationState(stage=stage))
        h.modules["migration"].reset("progress").answer("progress", replace(
            NOT_MOVING, profiles_done=1, profiles_total=2, devices_done=1, devices_total=3, complete=False))
        await h.press(OPEN)
        assert {d.split(":")[3] for d in _card.datas(h.shown) if d.startswith("set:mig:")} == buttons
        assert (words.progress((1, 2), (1, 3)) in h.shown) is (stage == "running")
        assert (words.MOVING in h.shown) is (stage == "running")


async def test_a_move_begun_by_a_new_kernel_offers_no_cancel(sockdir):
    async with stand(sockdir) as h:
        h.modules["migration"].reset("state").answer("state", MigrationState(stage="running", driven=True))
        await h.press(OPEN)
        assert {d.split(":")[3] for d in _card.datas(h.shown) if d.startswith("set:mig:")} == {"finish", "pending"}


@pytest.mark.parametrize("stage,shown", [("prepared", True), ("running", False), ("off", False)])
async def test_moved_before_the_cancel_are_named_only_while_the_window_stands(sockdir, stage, shown):
    async with stand(sockdir) as h:
        h.modules["migration"].reset("state").answer("state", MigrationState(stage=stage))
        h.modules["migration"].reset("orphans").answer("orphans", [5, 6])
        await h.press(OPEN)
        assert ("set:mig:do:orphans:" in _card.datas(h.shown)) is shown


@pytest.mark.parametrize("slots,shown", [([], False), ([1], True)])
async def test_link_keys_are_offered_only_with_a_gateway_that_takes_them(sockdir, slots, shown):
    async with stand(sockdir) as h:
        h.modules["slots"].reset("rekey_slots").answer("rekey_slots", slots)
        await h.press(OPEN)
        assert ("set:lk:do:pick:" in _card.datas(h.shown)) is shown


@pytest.mark.parametrize("alive,said", [(MEASURED, words.alive("").strip()), (replace(MEASURED, ok=False), words.DOWN),
                                        (replace(MEASURED, ok=None, at=None), words.UNMEASURED)])
async def test_the_awg_row_says_what_was_measured(sockdir, alive, said):
    async with stand(sockdir) as h:
        h.modules["peers"].reset("alive").answer("alive", alive)
        await h.press(OPEN)
        assert said in h.shown


async def test_one_yes_restarts_awg_once_and_measures_it_fresh(sockdir):
    """Второе касание приходит, пока первое ждёт перезапуска."""
    async with stand(sockdir) as h:
        await h.press(OPEN)
        await h.press(_do("awg"))
        assert words.AWG_ASK in h.shown and "set:svc:do:awg!:" in _card.datas(h.shown)
        h.modules["peers"].reset("restart").answer_with("restart", lambda: time.sleep(0.3))
        await asyncio.gather(h.press(_do("awg!")), h.press(_do("awg!")))
        peers = h.modules["peers"]
        assert len(peers.calls_of("restart")) == 1 and len(peers.calls_of("alive_refresh")) == 1
        assert (words.AWG_DONE, False) in h.answers


async def test_yes_without_the_question_restarts_nothing(sockdir):
    async with stand(sockdir) as h:
        await h.press(_do("awg!"))
        await h.press(_do("bot!"))
        assert h.modules["peers"].calls_of("restart") == [] and h.modules["updates"].calls_of("restart") == []


@pytest.mark.parametrize("refusal,said,alert", [
    (("unavailable", HOST_FAILED), toast_cap(words.awg_failed("awg-quick: <iface> down")), True),
    (("timeout", {}), None, True)])
async def test_a_refused_awg_restart_names_the_host_reason_and_an_unknown_one_is_not_a_failure(sockdir, refusal, said,
                                                                                              alert):
    async with stand(sockdir) as h:
        h.modules["peers"].reset("restart").refuse("restart", *refusal)
        await h.press(_do("awg"))
        await h.press(_do("awg!"))
        got, shown_alert = h.answers[-1]
        assert shown_alert is alert and (got == said if said else words.awg_failed("").partition(":")[0] not in got)
        assert h.modules["peers"].calls_of("alive_refresh") == [] and "set:svc:do:awg:" in _card.datas(h.shown)


async def test_a_silent_measurement_after_the_restart_is_still_a_restart(sockdir):
    async with stand(sockdir) as h:
        h.modules["peers"].reset("alive_refresh").refuse("alive_refresh", "unavailable",
                                                         {"via": "core", "code": "unavailable"})
        await h.press(_do("awg"))
        await h.press(_do("awg!"))
        assert h.answers[-1] == (words.AWG_DONE, False)


@pytest.mark.parametrize("refusal", [None, ("unavailable", {"why": "closed"})], ids=["answered", "cut"])
async def test_the_bot_restart_promises_before_the_order_and_keeps_the_promise(sockdir, refusal):
    async with stand(sockdir) as h:
        if refusal is not None:
            h.modules["updates"].reset("restart").refuse("restart", *refusal)
        await h.press(_do("bot"))
        assert "set:svc:do:bot!:" in _card.datas(h.shown)
        await h.press(_do("bot!"))
        assert h.shown == words.BOT_GOING
        await h.press(_do("bot!"))
        assert len(h.modules["updates"].calls_of("restart")) == 1
        assert await h.s.db.run(meta.pop_restart) == (UID, MID)


async def test_a_refused_bot_restart_withdraws_the_promise_and_brings_the_section_back(sockdir):
    async with stand(sockdir) as h:
        h.modules["updates"].reset("restart").refuse("restart", "unavailable", {"via": "core", "code": "failed"})
        await h.press(_do("bot"))
        await h.press(_do("bot!"))
        assert await h.s.db.run(meta.pop_restart) is None
        said, alert = h.answers[-1]
        assert "set:svc:do:bot:" in _card.datas(h.shown) and alert and words.bot_failed("").partition(":")[0] in said


async def test_a_refused_restart_leaves_the_promise_of_another_chat(sockdir):
    async with stand(sockdir) as h:
        def taken() -> None:                                # приказ соседа принят раньше: обещание уже его
            meta.set_restart(h.s.db, UID + 1, MID)
            raise ApiError("busy", {"why": "restart"})
        h.modules["updates"].reset("restart").answer_with("restart", taken)
        await h.press(_do("bot"))
        await h.press(_do("bot!"))
        assert await h.s.db.run(meta.pop_restart) == (UID + 1, MID)


async def test_a_button_of_an_earlier_release_restarts_nothing(sockdir):
    async with stand(sockdir) as h:
        await h.press(_do("token"))
        assert h.modules["updates"].calls_of("restart") == [] and _card.bodies(h.s) == []
