"""Ответ бота — по поколению вопроса «кто ты»; переспрос бота на сервере тактом периода `monitor`.

Цена ошибки: ответ, начатый до постановки, переписывает номер бота прежним и снимает слово о новом; два ответа
пишутся в порядке окончания — поздний отказ прежнего соединения стирает свежее слово; ответ, начатый до включения,
становится его итогом — «включён» без слова бота на лежащем токене; на сервере слово о Telegram с загрузки стоит
«не узнать» до переподключения бота.
"""
from __future__ import annotations

import threading

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.build import ASK_JOB
from awgbot.agent.channels.telegram.store import LINK, Store
from awgbot.agent.kernel.sched import Period
from awgbot.proto.errors import ApiError
from tests5.kit import FakeHost, fake

from . import _make
from ._make import BOT_ID, TOKEN
from .test_adapter_lay import OLD_ID, _stand, bot, info


def _held_first(first, then):
    """Бот, чей первый ответ «кто ты» ждёт слова теста (`go`), а начало ответа видно (`began`)."""
    began, go = threading.Event(), threading.Event()
    calls: list[int] = []

    def identity():
        calls.append(1)
        if len(calls) == 1:
            began.set()
            assert go.wait(10), "тест не отпустил первый ответ"
            return first
        return then
    ui = fake(telegram_api.Ui)
    ui.answer_with("identity", identity)
    return ui, began, go


def test_an_answer_begun_before_a_lay_is_not_written(tmp_path):
    host = _make.bot_host()
    st = _stand(tmp_path, host)
    ui = fake(telegram_api.Ui)

    def identity():
        st.api.adapter_lay(TOKEN)                  # постановка легла, пока прежний бот отвечал
        return info(OLD_ID)
    ui.answer_with("identity", identity)
    st.ui_place.plug(ui)
    st.api.adapter_up()
    now = st.api.adapter()
    assert (now.number, now.waiting, now.heard) == (BOT_ID, True, None), now
    assert Store(st.kernel).get(LINK) == {"wait": BOT_ID, "refused": False}, "ответ прежнего бота тронул ожидание"


def test_an_answer_begun_earlier_than_a_written_one_is_not_written(tmp_path):
    ui, began, go = _held_first(info(BOT_ID), info(OLD_ID))
    st = _make.stand_tg(tmp_path, ui=ui)
    early = threading.Thread(target=st.api.adapter_up, daemon=True)
    early.start()
    assert began.wait(10)
    st.api.adapter_up()                            # начат позже, ответил раньше
    go.set()
    early.join(10)
    assert not early.is_alive()
    now = st.api.adapter()
    assert (now.on, now.number) == (True, OLD_ID), "поздний ответ на ранний вопрос перекрыл свежий"


def test_an_answer_begun_earlier_than_one_still_going_is_written(tmp_path):
    """Ответ на ранний вопрос, пришедший первым, пишется: позже начатый ещё не записан."""
    ui = bot(info(BOT_ID), info(OLD_ID))
    st = _make.stand_tg(tmp_path, ui=ui)
    st.api.adapter_up()
    assert st.api.adapter().number == BOT_ID
    st.api.adapter_up()
    assert st.api.adapter().number == OLD_ID


def test_an_answer_begun_before_an_enable_is_not_its_verdict(tmp_path):
    host = FakeHost()
    called = threading.Event()
    host.answer_with("unit.adapter_on", lambda adapter: called.set())
    host.answer("unit.adapter_settle", "idle")
    ui, began, go = _held_first(info(BOT_ID), info(BOT_ID))
    st = _make.stand_tg(tmp_path, host=host, ui=ui)
    early = threading.Thread(target=st.api.adapter_up, daemon=True)
    early.start()
    assert began.wait(10)
    got: list[object] = []

    def enable() -> None:
        try:
            got.append(st.api.adapter_on())
        except ApiError as e:
            got.append(e)
    on = threading.Thread(target=enable, daemon=True)
    on.start()
    assert called.wait(10), "включение не дошло до службы хоста"
    go.set()                                       # ответ на вопрос, заданный до включения, пришёл во время ожидания
    early.join(10)
    st.base.halt.set()                             # других ответов не будет: ожидание кончается как по сроку
    on.join(10)
    assert not on.is_alive()
    assert len(got) == 1 and isinstance(got[0], ApiError), got
    assert (got[0].name, got[0].data.get("check")) == ("failed", "unreachable"), got[0]
    assert [c["accepted"] for c in host.calls_of("unit.adapter_settle")] == [False]


# ── переспрос на сервере ─────────────────────────────────────────────────────

def test_the_server_asks_the_bot_each_monitor_period(tmp_path):
    ui = bot(info(BOT_ID), info(BOT_ID, ok=False, why="unreachable"))
    st = _make.stand_tg(tmp_path, ui=ui)
    st.api.adapter_up()                            # привет бота
    assert st.api.adapter().heard == "ok"
    st.tick(ASK_JOB)
    now = st.api.adapter()
    assert (now.on, now.heard) == (True, "unreachable"), now
    assert ui.ops().count("identity") == 2
    job = st.sched.jobs[ASK_JOB]
    assert (job.when, job.roles) == (Period("monitor"), frozenset({"server"})), job


def test_the_server_tick_does_not_ask_with_the_adapter_off(tmp_path):
    ui = bot(info(BOT_ID))
    st = _make.stand_tg(tmp_path, ui=ui)
    st.tick(ASK_JOB)
    assert ui.ops() == [], "бот спрошен при выключенном адаптере"


def test_the_gateway_asks_by_its_own_monitor_tick_not_by_this_one(tmp_path):
    st = _make.stand_tg(tmp_path, role="gateway", ui=bot(info(BOT_ID)))
    assert ASK_JOB not in st.sched.jobs
