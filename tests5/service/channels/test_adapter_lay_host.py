"""Итог положенного токена (`adapter_lay`), когда служба хоста отказывает: итогу «не принят»
(`unit.adapter_settle`), второй постановке поверх ждущей итога (`unit.adapter_put`); агент, остановленный между
ответом службы хоста и записью итога; привет бота во время вызова службы хоста.

Цена ошибки: служба хоста вернула прежний файл, а агент ждёт итога вечно — отметка «не принят» не встаёт, документ
ставит тот же мёртвый токен по кругу, каждый привет вернувшегося бота снова зовёт итог; агент после перезапуска
спрашивает об итоге бота, которого уже нет; вторая постановка легла файлом, а агент ждёт первого номера — новый бот
не принят никогда; привет, пришедший, пока служба хоста перезапускает бота, теряет итог.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.store import LINK, Store
from awgbot.core.unit.model import UnitState
from awgbot.proto.errors import ApiError

from . import _make
from ._make import Absent, BOT_ID, OLD_TOKEN, TOKEN
from .test_adapter_lay import OLD_ID, THIRD, THIRD_ID, _stand, bot, hello, info, settles


class Stopped(Exception):
    """Процесс агента остановлен посреди вызова: служба хоста итог исполнила, ответ до записи не дошёл."""


@pytest.fixture
def host():
    return _make.bot_host()


def _laid_over_old(tmp_path, host):
    """Принятый прежний бот, поверх — положенный токен, который ждёт итога."""
    st = _stand(tmp_path, host)
    st.api.adapter_lay(OLD_TOKEN)
    hello(st, bot(info(OLD_ID)))
    st.api.adapter_lay(TOKEN)
    return st


def _rebuilt(st, host, ui):
    """Новый процесс агента над той же базой; бот, подключившийся к нему, — `ui`."""
    from awgbot.agent.channels.telegram import build as telegram_build
    from awgbot.agent.channels.telegram._host import core as telegram_host
    from tests5.kit import plugged
    place = plugged(Absent(telegram_api.Ui), ui)
    return telegram_build.build(st.base, host=telegram_host.Core(host), ui=place, monotonic=st.clock.monotonic).api


# ── отказ итогу «не принят» ──────────────────────────────────────────────────

@pytest.mark.parametrize("why", ["restart"])
def test_a_refused_restart_or_stop_still_settles_the_refusal(tmp_path, host, why):
    """Прежний файл уже на месте — итог вынесен: ожидание прочь, отметка стоит (отказ остановки — итог не доведён:
    `test_adapter_settle_edges`)."""
    st = _laid_over_old(tmp_path, host)
    host.reset("unit.adapter_settle")
    host.refuse("unit.adapter_settle", "failed", why=why)
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    now = st.api.adapter()
    assert (now.on, now.number, now.waiting, now.refused) == (True, 0, False, True), now
    hello(st, bot(info(OLD_ID)))
    assert settles(host) == [True, False], "итог повторён после вынесенного"
    assert st.api.adapter().number == OLD_ID, "номер вернувшегося бота не узнан приветом"


@pytest.mark.parametrize("code,why", [("failed", "prev"), ("busy", "lock"), ("unavailable", "")])
def test_another_host_refusal_keeps_waiting_and_the_next_hello_repeats_the_refusal(tmp_path, host, code, why):
    st = _laid_over_old(tmp_path, host)
    host.reset("unit.adapter_settle")
    host.refuse("unit.adapter_settle", code, why=why)
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    assert st.api.adapter().waiting, "итог снят, хотя служба хоста его не исполнила"
    host.reset("unit.adapter_settle")
    host.answer("unit.adapter_settle", "restored")
    ui = bot(info(OLD_ID))
    hello(st, ui)
    assert settles(host) == [True, False, False]
    assert ui.ops() == [], "о вынесенном итоге снова спрошен бот"
    now = st.api.adapter()
    assert (now.on, now.number, now.waiting, now.refused) == (True, 0, False, True), now


def test_a_stop_between_the_host_answer_and_the_record_repeats_the_refusal_without_asking(tmp_path, host):
    st = _laid_over_old(tmp_path, host)
    host.reset("unit.adapter_settle")

    def stopped(adapter: str, accepted: bool) -> str:
        raise Stopped
    host.answer_with("unit.adapter_settle", stopped)
    with pytest.raises(Stopped):
        hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    host.reset("unit.adapter_settle")
    host.answer("unit.adapter_settle", "idle")              # итог уже исполнен: повтор ничего не трогает
    host.answer("unit.state", UnitState("active", "enabled", "success"))   # прежний вернулся: юнит включён
    ui = bot(info(OLD_ID))
    again = _rebuilt(st, host, ui)
    assert again.adapter().waiting, "итог, не подтверждённый службой хоста, потерян с перезапуском агента"
    again.adapter_up()
    assert settles(host) == [True, False, False], "итог «не принят» не повторён"
    assert ui.ops() == [], "о вынесенном итоге спрошен бот после перезапуска"
    now = again.adapter()
    assert (now.on, now.number, now.waiting, now.refused) == (True, 0, False, True), now


# ── вторая постановка: служба хоста отказала ─────────────────────────────────

@pytest.mark.parametrize("why", ["enable", "restart"])
def test_a_second_lay_refused_after_the_file_was_placed_waits_for_its_own_number(tmp_path, host, why):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    host.fail_after.append(why)
    with pytest.raises(ApiError) as e:
        st.api.adapter_lay(THIRD)
    assert e.value.name == "unavailable", e.value
    assert [t.strip() for t in host.file] == [THIRD.encode()], "служба хоста вернула отложенное в ожидании"
    assert st.api.adapter().waiting
    hello(st, bot(info(BOT_ID)))
    assert settles(host) == [], "итог по номеру файла, которого больше нет"
    hello(st, bot(info(THIRD_ID)))
    assert settles(host) == [True]


@pytest.mark.parametrize("code,why", [("invalid", "shape"), ("busy", "lock"), ("failed", "write")])
def test_a_second_lay_refused_before_the_file_keeps_the_first_wait(tmp_path, host, code, why):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    host.reset("unit.adapter_put")
    host.refuse("unit.adapter_put", code, why=why)
    with pytest.raises(ApiError):
        st.api.adapter_lay(THIRD)
    hello(st, bot(info(BOT_ID)))
    assert settles(host) == [True], "прежнее ожидание не вернулось"


def test_a_first_lay_refused_after_the_file_leaves_no_wait_and_the_old_file(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(OLD_TOKEN)
    hello(st, bot(info(OLD_ID)))
    host.fail_after.append("restart")
    with pytest.raises(ApiError):
        st.api.adapter_lay(TOKEN)
    assert [t.strip() for t in host.file] == [OLD_TOKEN.encode()]
    assert st.api.adapter().waiting is False
    hello(st, bot(info(BOT_ID)))
    assert settles(host) == [True]


# ── привет во время вызова службы хоста ──────────────────────────────────────

def test_a_hello_from_another_thread_during_the_host_call_is_not_lost(tmp_path, host):
    """Бот на новом токене поздоровался раньше, чем служба хоста ответила: ожидание уже записано, привет ждёт
    замка постановки и выносит итог."""
    st = _stand(tmp_path, host)
    seen: list[dict[str, object]] = []
    started = threading.Event()

    def greet() -> None:
        started.set()
        hello(st, bot(info(BOT_ID)))
    t = threading.Thread(target=greet, daemon=True)

    def during() -> None:
        seen.append(Store(st.kernel).get(LINK))
        t.start()
        assert started.wait(10), "привет не начался"
    host.restarted.append(during)
    st.api.adapter_lay(TOKEN)
    t.join(10)
    assert not t.is_alive(), "привет не дождался конца постановки"
    assert seen == [{"wait": BOT_ID, "refused": False}], "ожидание записано после вызова службы хоста"
    assert settles(host) == [True]
    now = st.api.adapter()
    assert (now.number, now.waiting) == (BOT_ID, False), now
