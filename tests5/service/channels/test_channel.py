"""Механизмы канала: `check`, `take`, `hand`, `prepare`, желаемое Telegram (`want`, `want_put`), слово опроса
(`poll_said`), часть интерфейса (`ui_*`) — и сервер без адаптера как законное состояние.

Цена ошибки: сервер ставит свой адрес приёма и сам у себя отнимает канал; канал забирается в
порядке, при котором два опроса одним токеном дают чередующиеся 409, а сообщения людей теряются;
человеку говорят «канал завис» раньше или позже назначенной попытки; бот начинает опрос до того,
как ему назвали желаемое; сервер «настроить позже» считает отсутствие бота сбоем в каждом такте и
каждой операции; часть интерфейса из резервной копии теряется, пока бота нет.
"""
from __future__ import annotations

import os

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import HookInfo, PeerRef, UiLoaded, Want
from awgbot.proto.errors import ApiError
from tests5.kit import fake

from . import _make

SIG = "sig_telegram_want_changed"


def _part(tmp_path, text: bytes = b"DUMMY-ui-part") -> int:
    path = tmp_path / f"part-{len(text)}-{os.getpid()}"
    path.write_bytes(text)
    return os.open(path, os.O_RDONLY)


# ── сервер без адаптера ──────────────────────────────────────────────────────

def test_without_a_bot_check_is_unknown_and_not_a_refusal(tmp_path):
    st = _make.stand_tg(tmp_path)
    assert st.api.check().owner == "unknown", "без бота канал назван чьим-то (или отказ)"


def test_without_a_bot_hand_answers_the_failed_state_with_no_adapter(tmp_path):
    """Передача без бота — ответ `Handed` в состоянии `failed/no_adapter`, а не отказ операции: автомат права
    отвечать читает исход передачи одним видом."""
    st = _make.stand_tg(tmp_path, pair=_make.pair())
    got = st.api.hand(1)
    assert (got.state, got.why) == ("failed", "no_adapter"), "передача без бота названа удачной"


def test_without_a_bot_ui_export_fails_with_no_adapter(tmp_path):
    st = _make.stand_tg(tmp_path)
    with pytest.raises(ApiError) as e:
        st.api.ui_export("all")
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_adapter")


def test_without_a_bot_a_ui_part_waits_and_is_given_when_it_comes(tmp_path):
    st = _make.stand_tg(tmp_path)
    part = st.api.ui_put("all", _part(tmp_path))
    assert st.api.ui_pending() == part, "часть интерфейса без бота потеряна"
    fd = st.api.ui_take(part.print)
    assert os.read(fd, 100) == b"DUMMY-ui-part"
    st.api.ui_taken(part.print, UiLoaded(menus=0, marks=0, snaps=1, why=""))
    assert st.api.ui_pending() is None, "принятая часть ждёт снова"


def test_a_newer_ui_part_of_the_same_scope_replaces_the_waiting_one(tmp_path):
    st = _make.stand_tg(tmp_path)
    st.api.ui_put("all", _part(tmp_path, b"DUMMY-first"))
    second = st.api.ui_put("all", _part(tmp_path, b"DUMMY-second-part"))
    assert st.api.ui_pending() == second
    with pytest.raises(ApiError) as e:
        st.api.ui_take("0" * 16)
    assert e.value.data.get("why") == "no_part"


def test_with_a_bot_a_ui_part_is_handed_to_it_at_once(tmp_path):
    ui = fake(telegram_api.Ui)
    ui.answer("ui_import", UiLoaded(menus=2, marks=0, snaps=0, why=""))
    st = _make.stand_tg(tmp_path, ui=ui)
    st.api.ui_put("menus", _part(tmp_path))
    assert [c["scope"] for c in ui.calls_of("ui_import")] == ["menus"], "часть не отдана боту на связи"


def test_a_part_the_bot_took_at_once_drops_the_older_waiting_one_of_its_scope(tmp_path):
    """Бот не взял первую часть (отказал), она ждёт; вторую того же вида взял сразу — первая больше не ждёт:
    иначе после перезапуска бот накатил бы более старое состояние интерфейса поверх нового."""
    ui = fake(telegram_api.Ui)
    ui.raises("ui_import", ApiError("unavailable", {"why": "DUMMY"}))
    st = _make.stand_tg(tmp_path, ui=ui)
    first = st.api.ui_put("all", _part(tmp_path, b"DUMMY-first"))
    assert st.api.ui_pending() == first
    ui.reset("ui_import").answer("ui_import", UiLoaded(menus=0, marks=0, snaps=1, why=""))
    st.api.ui_put("all", _part(tmp_path, b"DUMMY-second-part"))
    assert st.api.ui_pending() is None, "прежняя часть осталась ждать после принятой ботом новой"
    with pytest.raises(ApiError) as e:
        st.api.ui_take(first.print)
    assert e.value.data.get("why") == "no_part"


def test_without_a_bot_the_ticks_are_not_failures(tmp_path):
    st = _make.stand_tg(tmp_path)
    for name in st.sched.jobs:
        st.tick(name)                                        # ни один такт не поднимает
    assert st.fakehost.ops() == [], "без пары такты канала ходили к службе хоста"


def test_the_start_names_poll_as_wanted_in_a_role_without_a_pair(tmp_path):
    st = _make.stand_tg(tmp_path)
    assert st.api.want().mode == "off", "до названного желаемого бот вправе опрашивать"
    st.start()
    assert st.api.want().mode == "poll", "сервер без пары не назвал опрос — бот, когда появится, молчит"


# ── желаемое Telegram ────────────────────────────────────────────────────────

def test_want_put_signals_the_interface_only_on_a_change(tmp_path):
    st = _make.stand_tg(tmp_path)
    st.api.want_put(Want("poll"))
    st.api.want_put(Want("poll"))
    st.api.want_put(Want("webhook", url="https://203.0.113.5:8443/DUMMY", pool=("203.0.113.0/24",)))
    assert st.events.signals() == [SIG, SIG], "сигнал о желаемом — без изменения или пропущен"
    assert st.api.want().url == "https://203.0.113.5:8443/DUMMY"


def test_poll_said_is_passed_to_the_pair_as_is(tmp_path):
    p = _make.pair()
    st = _make.stand_tg(tmp_path, pair=p)
    st.api.poll_said("away", "webhook", "https://203.0.113.5:8443/DUMMY")
    assert p.calls_of("poll_said") == [{"word": "away", "why": "webhook", "url": "https://203.0.113.5:8443/DUMMY"}]


# ── чей канал ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("info, owner", [
    (HookInfo(url="", pending=0), "mine"),
    (HookInfo(url="https://203.0.113.5:8443/DUMMY", pending=3), "peer"),
    (None, "unknown"),
])
def test_check_reads_the_owner_from_the_receive_address(tmp_path, info, owner):
    tg = fake(telegram_api.TgExec)
    tg.answer("webhook_info", info)
    st = _make.stand_tg(tmp_path, tg=tg)
    got = st.api.check()
    assert got.owner == owner, "адрес приёма стоит — а канал назван своим (сервер свой адрес не ставит)"
    if info is not None and info.url:
        assert got.pending == 3


# ── передача ─────────────────────────────────────────────────────────────────

def _ordered():
    order: list[str] = []
    tg = fake(telegram_api.TgExec)
    tg.answer_with("delete_webhook", lambda: order.append("delete_webhook") or True)
    tg.answer_with("poll_start", lambda: order.append("poll_start") or True)
    tg.answer("webhook_info", HookInfo(url="", pending=0))
    p = fake(telegram_api.Pair)
    p.answer("paired", True)
    p.answer("serving", False)
    p.answer_with("took", lambda: order.append("took"))
    return order, tg, p


def test_take_drops_the_receive_address_then_tells_the_pair_then_starts_polling(tmp_path):
    order, tg, p = _ordered()
    st = _make.stand_tg(tmp_path, tg=tg, pair=p)
    got = st.api.take(3, False, "back", 0)
    assert got.state == "taken"
    assert order == ["delete_webhook", "took", "poll_start"], f"порядок взятия канала нарушен: {order}"


def test_failed_takes_are_counted_per_epoch_and_step_and_stuck_exactly_on_tell_at(tmp_path):
    tg = fake(telegram_api.TgExec)
    tg.refuse("delete_webhook", "unavailable", {"via": "bot"})
    tg.answer("webhook_info", None)
    st = _make.stand_tg(tmp_path, tg=tg, pair=_make.pair())
    one = st.api.take(3, False, "back", 3)
    two = st.api.take(3, False, "back", 3)
    three = st.api.take(3, False, "back", 3)
    assert [(t.state, t.tries, t.stuck) for t in (one, two, three)] == \
        [("retry", 1, False), ("retry", 2, False), ("retry", 3, True)], "счёт попыток или «пора сказать» не тот"
    assert st.api.take(0, False, "back", 3).tries == 4, "эпоха 0 (не прочиталась) стёрла счёт"
    assert st.api.take(4, False, "back", 3).tries == 1, "другая эпоха того же шага не начала счёт заново"


def test_a_successful_take_clears_the_count(tmp_path):
    bot_up = [False]

    def delete_webhook() -> bool:
        if not bot_up[0]:
            raise ApiError("unavailable", {"via": "bot"})
        return True

    tg = fake(telegram_api.TgExec)
    tg.answer_with("delete_webhook", delete_webhook)
    tg.answer("poll_start", True)
    tg.answer("webhook_info", HookInfo(url="", pending=0))
    st = _make.stand_tg(tmp_path, tg=tg, pair=_make.pair())
    assert st.api.take(3, False, "back", 0).state == "retry"
    bot_up[0] = True
    assert st.api.take(3, False, "back", 0).state == "taken"
    bot_up[0] = False
    assert st.api.take(3, False, "back", 0).tries == 1, "удачная попытка не сняла счёт"


def test_prepare_tells_the_guest_it_may_receive_and_a_repeat_breaks_nothing(tmp_path):
    p = _make.pair()
    st = _make.stand_tg(tmp_path, pair=p)
    st.api.prepare(PeerRef("Сервер 2"))
    st.api.prepare(PeerRef("Сервер 2"))
    assert len(p.calls_of("guest_allow")) >= 1, "гостевому экземпляру не сказано, что принимать можно"


def test_the_gateway_and_the_guest_do_not_serve_the_pair_operations():
    served = telegram_api.SERVED
    assert {"prepare", "hand", "take"} <= telegram_api.SERVED["server"]
    assert not {"prepare", "hand", "take", "pool", "pool_refresh"} & served["gateway"]
    assert not {"adapter_put", "adapter_off", "probe"} & served["guest"], "гостевой экземпляр меняет токен основы"
