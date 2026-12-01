"""Постановка токена без ожидания (`adapter_lay`, шлюз: раздел `bot` документа) и итог по слову бота (`adapter_up`).

Цена ошибки: поток канала шлюза держится минуту на каждом документе и юнит бота включается и выключается по кругу;
«Telegram не ответил» возвращает прежний токен, и новый не встаёт никогда; прежний бот в окне перезапуска «отвергает»
новый токен; ожидание итога теряется с перезапуском агента — служба хоста держит отложенный файл вечно; токен бота
оседает в состоянии или журнале.
"""
from __future__ import annotations

import dataclasses
import logging
import threading

import pytest

from awgbot.agent.access.model import rule_of
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import AdapterInfo, BotIdentity
from awgbot.agent.channels.telegram.store import BOT, LINK, Store
from awgbot.core.unit.model import AdapterPut
from awgbot.proto.errors import ApiError
from tests5.kit import fake

from . import _make
from ._make import Absent, BOT_ID, OLD_TOKEN, TOKEN

OLD_ID = 987654321
THIRD = "555555555:DUMMY" + "c" * 30
THIRD_ID = 555555555


def info(bot_id: int, ok: bool = True, why: str = "") -> AdapterInfo:
    return AdapterInfo(provider="telegram", bot_id=bot_id, username=f"dummy{bot_id}_bot", name="DUMMY", ok=ok,
                       why=why)                           # type: ignore[arg-type]


def bot(*identities: AdapterInfo) -> object:
    """Соединение бота: на «кто ты» отвечает по порядку `identities` (последний ответ — на все следующие)."""
    ui = fake(telegram_api.Ui)
    for i in identities:
        ui.answer("identity", i)
    ui.answer_with("getme", lambda token: BotIdentity(id=int(token.split(":")[0]), username="dummy_bot",
                                                      name="DUMMY"))
    return ui


@pytest.fixture
def host():
    return _make.bot_host()


def _stand(tmp_path, host, ui=None):
    """Стенд, где привет бота после перезапуска зовёт сам тест (`hello`): постановка не ждёт слова бота."""
    st = _make.stand_tg(tmp_path, host=host, ui=ui)
    host.restarted.clear()
    return st


def hello(st, ui) -> None:
    """Бот на новом токене подключился (новое соединение на месте порта) и поздоровался."""
    st.ui_place.plug(ui)
    st.api.adapter_up()


def settles(host) -> list[bool]:
    return [c["accepted"] for c in host.calls_of("unit.adapter_settle")]


def puts(host) -> int:
    return host.ops().count("unit.adapter_put")


# ── правило ──────────────────────────────────────────────────────────────────

def test_the_lay_is_not_open_to_the_wire_and_its_token_is_a_secret():
    from typing import get_type_hints
    from awgbot.agent.access.model import Rule
    from awgbot.proto.types import Hidden
    assert rule_of(telegram_api.Api.adapter_lay) == Rule(), "постановка токена без ожидания открыта с провода"
    hints = get_type_hints(telegram_api.Api.adapter_lay, include_extras=True)
    assert any(isinstance(m, Hidden) for m in hints["token"].__metadata__), "токен бота идёт в журнал действий"
    assert "adapter_lay" in telegram_api._ALL


# ── ответ сразу ──────────────────────────────────────────────────────────────

def test_the_lay_answers_without_a_word_from_the_bot(tmp_path, host):
    st = _stand(tmp_path, host)
    got = st.api.adapter_lay(TOKEN)
    assert host.ops() == ["unit.adapter_put"], "постановка без ожидания ждала итога или назвала его сама"
    assert host.secrets[0].strip() == TOKEN.encode()
    assert (got.on, got.number, got.waiting, got.refused) == (True, BOT_ID, True, False), got
    assert st.api.adapter() == got


def test_the_same_number_keeps_the_known_name_and_another_one_has_none_yet(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    hello(st, bot(info(BOT_ID)))
    again = st.api.adapter_lay("123456789:DUMMY" + "z" * 30)
    assert (again.number, again.handle) == (BOT_ID, f"dummy{BOT_ID}_bot"), again
    other = st.api.adapter_lay(THIRD)
    assert (other.number, other.handle, other.name) == (THIRD_ID, "", ""), other


def test_a_token_of_a_wrong_shape_is_refused_before_the_host(tmp_path, host):
    st = _stand(tmp_path, host)
    with pytest.raises(ApiError) as e:
        st.api.adapter_lay("not-a-token-but-long-enough")
    assert (e.value.name, e.value.data.get("why"), e.value.data.get("check")) == ("failed", "token", "shape")
    assert host.ops() == [], "служба хоста позвана с токеном не по форме"
    assert st.api.adapter().waiting is False


def test_a_slow_restart_is_not_a_refusal_and_the_wait_is_kept(tmp_path, host):
    host.reset("unit.adapter_put")
    host.refuse("unit.adapter_put", "timeout")
    st = _stand(tmp_path, host)
    got = st.api.adapter_lay(TOKEN)
    assert got.waiting and got.on, got
    hello(st, bot(info(BOT_ID)))
    assert settles(host) == [True]


def test_a_host_refusal_is_the_refusal_of_the_lay_and_no_wait_is_left(tmp_path, host):
    host.reset("unit.adapter_put")
    host.refuse("unit.adapter_put", "failed", why="restart")
    st = _stand(tmp_path, host)
    with pytest.raises(ApiError) as e:
        st.api.adapter_lay(TOKEN)
    assert e.value.name == "unavailable", e.value
    assert st.api.adapter().waiting is False
    hello(st, bot(info(BOT_ID)))
    assert settles(host) == [], "итог назван постановке, которой служба хоста не приняла"


# ── итог по слову бота ───────────────────────────────────────────────────────

def test_the_bot_naming_itself_by_the_token_number_settles_it_once(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    ui = bot(info(BOT_ID))
    hello(st, ui)
    st.api.adapter_up()
    assert settles(host) == [True], "итог принятого токена не назван или назван дважды"
    now = st.api.adapter()
    assert (now.on, now.number, now.handle, now.waiting, now.refused) == \
        (True, BOT_ID, f"dummy{BOT_ID}_bot", False, False), now


def test_a_refusal_with_a_previous_token_puts_it_back_and_marks_the_lay(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(OLD_TOKEN)
    hello(st, bot(info(OLD_ID)))
    st.api.adapter_lay(TOKEN)
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    assert settles(host) == [True, False]
    now = st.api.adapter()
    assert (now.on, now.number, now.waiting, now.refused) == (True, 0, False, True), now
    hello(st, bot(info(OLD_ID)))                          # вернувшийся прежний бот называет себя как обычно
    now = st.api.adapter()
    assert (now.on, now.number, now.refused) == (True, OLD_ID, True), now
    assert settles(host) == [True, False], "привет вернувшегося бота назван итогом ещё раз"


def test_a_refusal_without_a_previous_token_turns_the_adapter_off(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    assert settles(host) == [False]
    now = st.api.adapter()
    assert (now.on, now.waiting, now.refused) == (False, False, True), now


@pytest.mark.parametrize("answer", [info(BOT_ID, ok=False, why="unreachable"), info(BOT_ID, ok=False),
                                    info(THIRD_ID)], ids=["unreachable", "no_reason", "another_bot"])
def test_no_outcome_until_the_bot_says_it(tmp_path, host, answer):
    st = _stand(tmp_path, host)
    before = st.api.adapter_lay(TOKEN)
    hello(st, bot(answer))
    assert settles(host) == [], "итог назван без слова бота о новом токене"
    # слово бота о Telegram пишется на каждый ответ — запись бота сверяется без него
    assert dataclasses.replace(st.api.adapter(), heard=None) == before, "запись бота тронута ответом не об итоге"
    hello(st, bot(info(BOT_ID)))
    assert settles(host) == [True]


def test_no_bot_on_the_wire_is_no_outcome(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    hello(st, Absent(telegram_api.Ui))
    assert settles(host) == []
    assert st.api.adapter().waiting


def test_the_connection_present_at_the_lay_does_not_judge_the_new_token(tmp_path, host):
    """Прежний бот, ещё на связи в окне перезапуска, с отозванным токеном сказал бы «Telegram не принял» — о новом
    токене это не итог."""
    old = bot(info(OLD_ID, ok=False, why="refused"))
    st = _stand(tmp_path, host, ui=old)
    st.api.adapter_lay(TOKEN)
    st.api.adapter_up()
    assert settles(host) == [] and old.ops() == [], "ответ прежнего соединения вынес итог новому токену"
    hello(st, bot(info(BOT_ID)))
    assert settles(host) == [True]


def test_a_second_lay_before_the_outcome_waits_once_for_the_last_number(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    st.api.adapter_lay(THIRD)
    hello(st, bot(info(BOT_ID)))
    assert settles(host) == [], "итог по первому номеру после второй постановки"
    hello(st, bot(info(THIRD_ID)))
    assert settles(host) == [True]
    assert st.api.adapter().number == THIRD_ID


def test_turning_the_adapter_off_drops_the_wait_and_the_mark(tmp_path, host):
    host.answer("unit.adapter_off", True)
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    st.api.adapter_off()
    now = st.api.adapter()
    assert (now.on, now.waiting, now.refused) == (False, False, False), now
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    assert settles(host) == []
    st.api.adapter_lay(TOKEN)
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    st.api.adapter_off()
    assert st.api.adapter().refused is False, "выключение не сняло отметку «не принят»"


def test_a_new_lay_drops_the_refused_mark(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    got = st.api.adapter_lay(THIRD)
    assert (got.waiting, got.refused) == (True, False), got


def test_an_agent_restart_while_waiting_settles_on_the_first_hello(tmp_path, host):
    from awgbot.agent.channels.telegram import build as telegram_build
    from awgbot.agent.channels.telegram._host import core as telegram_host
    from tests5.kit import plugged
    st = _stand(tmp_path, host, ui=bot(info(OLD_ID)))
    st.api.adapter_lay(TOKEN)
    # новый процесс над той же базой: память процесса заново, а бот, подключившийся к нему, — тот же объект места
    place = plugged(Absent(telegram_api.Ui), bot(info(BOT_ID)))
    again = telegram_build.build(st.base, host=telegram_host.Core(host), ui=place, monotonic=st.clock.monotonic).api
    assert again.adapter().waiting, "ожидание итога потеряно с перезапуском агента"
    again.adapter_up()
    assert settles(host) == [True]
    assert again.adapter().number == BOT_ID


def test_an_unparsed_link_record_is_as_none(tmp_path, host):
    st = _stand(tmp_path, host)
    st.api.adapter_lay(TOKEN)
    Store(st.kernel).put(LINK, {"wait": "x", "refused": "yes"})
    now = st.api.adapter()
    assert (now.waiting, now.refused) == (False, False), now


def test_the_token_is_kept_nowhere_but_at_the_host(tmp_path, host, caplog):
    secret = TOKEN.split(":", 1)[1]
    host.reset("unit.adapter_put")
    host.refuse("unit.adapter_put", "failed", why="write")
    st = _stand(tmp_path, host)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ApiError) as e:
            st.api.adapter_lay(TOKEN)
        host.reset("unit.adapter_put")
        host.answer_with("unit.adapter_put", lambda adapter, secret: AdapterPut(prev=False))
        st.api.adapter_lay(TOKEN)
        hello(st, bot(info(BOT_ID, ok=False, why="refused")))
    store = Store(st.kernel)
    kept = repr(store.get(LINK)) + repr(store.get(BOT)) + repr(e.value.data) + caplog.text
    assert secret not in kept, "токен бота в состоянии, журнале или данных отказа"


# ── серверный путь не сменился ───────────────────────────────────────────────

def test_without_a_laid_token_the_hello_does_not_take_the_lay_lock(tmp_path):
    """`adapter_put` ждёт слова бота под замком постановки; привет из другого потока его не ждёт — итог есть."""
    from tests5.kit import FakeHost
    h = FakeHost()
    laid = threading.Event()

    def put(adapter: str, secret: int) -> AdapterPut:
        laid.set()
        return AdapterPut(prev=False)
    h.answer_with("unit.adapter_put", put)
    h.answer("unit.adapter_settle", "kept")
    st = _make.stand_tg(tmp_path, host=h, ui=bot(info(BOT_ID)))
    done: list[object] = []
    t = threading.Thread(target=lambda: done.append(st.api.adapter_put(TOKEN)), daemon=True)
    t.start()
    assert laid.wait(10), "смена токена не дошла до службы хоста"
    st.api.adapter_up()
    t.join(10)
    assert done and done[0].number == BOT_ID, "смена токена с ожиданием не получила слова бота"
    assert [c["accepted"] for c in h.calls_of("unit.adapter_settle")] == [True]
    link = Store(st.kernel).get(LINK)
    assert "wait" not in link and "refused" not in link, "серверный путь завёл итог постановки без ожидания"
