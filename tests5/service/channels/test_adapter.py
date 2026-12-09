"""Адаптер Telegram установки: `adapter_put` (единственный путь и писатель токена), `adapter`, `adapter_up`,
`adapter_off`, `probe`; исполнение порта очереди «диалог открыт».

Цена ошибки: неверный токен, вписанный при установке, оставляет сервер без бота, а прежний рабочий
токен уже стёрт; токен бота попадает в журнал действий или текст отказа; Telegram не ответил с хоста,
а установщик говорит «токен неверный» и человек выбрасывает рабочий токен; без назначенного
администратора бота не поставить вовсе (первого администратора тогда не назначить); после смены
бота очередь отдаёт строки людям, которые новому боту не писали.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.access.model import TERMINAL, rule_of
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter, AdapterInfo, BotIdentity
from awgbot.proto.errors import ApiError
from tests5.kit import fake

from . import _make
from ._make import BOT_ID, OLD_TOKEN, TOKEN

OLD_ID = 987654321


def info(bot_id: int, ok: bool = True, why: str = "") -> AdapterInfo:
    return AdapterInfo(provider="telegram", bot_id=bot_id, username=f"dummy{bot_id}_bot", name="DUMMY", ok=ok,
                       why=why)                           # type: ignore[arg-type]


def bot(*identities: AdapterInfo) -> object:
    """Бот на связи: на вопрос «кто ты» отвечает по порядку `identities`."""
    ui = fake(telegram_api.Ui)
    for i in identities:
        ui.answer("identity", i)
    ui.answer_with("getme", lambda token: BotIdentity(id=int(token.split(":")[0]), username="dummy_bot",
                                                      name="DUMMY"))
    return ui


@pytest.fixture
def host():
    return _make.bot_host()


def _refusal(fn, *args) -> ApiError:
    with pytest.raises(ApiError) as e:
        fn(*args)
    return e.value


# ── правило ──────────────────────────────────────────────────────────────────

def test_adapter_put_is_open_to_the_terminal_also_while_nobody_is_administrator():
    r = rule_of(telegram_api.Api.adapter_put)
    assert r is not None and r.roles == frozenset({"admin"}) and r.via == TERMINAL and r.unclaimed, \
        "токен бота не поставить до назначения первого администратора (или его ставят из чата)"


def test_the_token_is_a_secret_on_the_way_in():
    from typing import get_type_hints
    from awgbot.proto.types import Hidden
    hints = get_type_hints(telegram_api.Api.adapter_put, include_extras=True)
    assert any(isinstance(m, Hidden) for m in hints["token"].__metadata__), "токен бота идёт в журнал действий"


# ── сверка токена ────────────────────────────────────────────────────────────

def test_an_accepted_token_switches_the_adapter_on_and_names_the_bot(tmp_path, host):
    st = _make.stand_tg(tmp_path, host=host, ui=bot(info(BOT_ID)))
    got = st.api.adapter_put(TOKEN)
    assert (got.on, got.number) == (True, BOT_ID), "принятый токен не включил адаптер"
    assert st.api.adapter() == got
    assert host.ops() == ["unit.adapter_put", "unit.adapter_settle"], "файл части бота пишет не служба хоста"
    assert host.calls_of("unit.adapter_settle") == [{"adapter": "telegram", "accepted": True}]
    assert host.secrets[0].strip() == TOKEN.encode(), "служба хоста получила не тот токен (или не дескриптором)"


def test_a_token_telegram_refused_puts_the_previous_one_back(tmp_path, host):
    st = _make.stand_tg(tmp_path, host=host, ui=bot(info(OLD_ID), info(BOT_ID, ok=False, why="refused")))
    st.api.adapter_put(OLD_TOKEN)
    err = _refusal(st.api.adapter_put, TOKEN)
    assert (err.name, err.data.get("why"), err.data.get("check")) == ("failed", "token", "refused")
    assert host.calls_of("unit.adapter_settle")[-1] == {"adapter": "telegram", "accepted": False}, \
        "не принятый Telegram токен остался в файле части бота"
    now = st.api.adapter()
    assert (now.on, now.number) == (True, OLD_ID), "прежний рабочий бот потерян"


def test_a_token_not_checked_because_telegram_did_not_answer_is_unreachable(tmp_path, host):
    clock_holder: list[object] = []

    def silent() -> AdapterInfo:
        clock_holder[0].shift(hours=1)                   # type: ignore[attr-defined]
        raise ApiError("unavailable", {"via": "bot"})

    ui = fake(telegram_api.Ui)
    ui.answer_with("identity", silent)
    ui.answer("getme", None)
    st = _make.stand_tg(tmp_path, host=host, ui=ui)
    clock_holder.append(st.clock)
    err = _refusal(st.api.adapter_put, TOKEN)
    assert (err.name, err.data.get("why"), err.data.get("check")) == ("failed", "token", "unreachable"), \
        "непроверенный токен назван неверным — человек выбросит рабочий токен"
    assert host.calls_of("unit.adapter_settle")[-1]["accepted"] is False
    assert st.api.adapter().on is False, "непроверенный токен включил адаптер"


def test_a_bot_that_says_telegram_did_not_answer_leaves_the_token_unchecked(tmp_path, host):
    st = _make.stand_tg(tmp_path, host=host, ui=bot(info(BOT_ID, ok=False, why="unreachable")))
    err = _refusal(st.api.adapter_put, TOKEN)
    assert (err.data.get("why"), err.data.get("check")) == ("token", "unreachable"), \
        "Telegram не ответил, а установщик скажет «токен неверный»"
    assert host.calls_of("unit.adapter_settle")[-1]["accepted"] is False


def _first_install(tmp_path, host, answer: AdapterInfo):
    """Первая установка: бота на связи нет; служба хоста ставит токен и поднимает бота — он подключается
    (провод ставит его на место порта) и отвечает, кто он."""
    st = _make.stand_tg(tmp_path, host=host)
    newbot = bot(answer)
    host.restarted.insert(0, lambda: st.ui_place.plug(newbot))
    return st


def test_at_the_first_install_a_token_telegram_refused_is_told_apart_from_an_unchecked_one(tmp_path, host):
    """Неверный токен — установщик просит другой; Telegram не ответил — «повторить / прервать / настроить
    позже»: различие приходит от бота и при первой установке, когда спросить токен заранее некого."""
    st = _first_install(tmp_path, host, info(BOT_ID, ok=False, why="refused"))
    err = _refusal(st.api.adapter_put, TOKEN)
    assert (err.data.get("why"), err.data.get("check")) == ("token", "refused"), \
        "неверный токен при первой установке не отличён от «Telegram не ответил»"
    assert host.calls_of("unit.adapter_settle") == [{"adapter": "telegram", "accepted": False}]
    assert st.api.adapter().on is False


def test_at_the_first_install_an_unanswered_telegram_is_unreachable(tmp_path):
    st = _first_install(tmp_path, h := _make.bot_host(), info(BOT_ID, ok=False, why="unreachable"))
    err = _refusal(st.api.adapter_put, TOKEN)
    assert err.data.get("check") == "unreachable"
    assert h.calls_of("unit.adapter_settle")[-1]["accepted"] is False


def test_at_the_first_install_an_accepted_token_switches_the_adapter_on(tmp_path, host):
    st = _first_install(tmp_path, host, info(BOT_ID))
    got = st.api.adapter_put(TOKEN)
    assert (got.on, got.number) == (True, BOT_ID)


def test_the_previous_bot_naming_itself_is_not_the_answer_about_the_new_token(tmp_path, host):
    """Пока служба хоста перезапускает бота, прежний ещё может назваться: его ответ — не о новом токене, и
    срок ждёт ответа нового (здесь не дождался — токен не проверен)."""
    clock: list = []

    def old_bot() -> AdapterInfo:
        clock[0].shift(minutes=5)
        return info(OLD_ID)

    ui = fake(telegram_api.Ui)
    ui.answer_with("identity", old_bot)
    ui.answer("getme", None)
    st = _make.stand_tg(tmp_path, host=host, ui=ui)
    clock.append(st.clock)
    err = _refusal(st.api.adapter_put, TOKEN)
    assert err.data.get("check") == "unreachable", "смена токена принята по ответу прежнего бота"
    assert host.calls_of("unit.adapter_settle")[-1]["accepted"] is False


def test_a_token_not_of_the_shape_touches_nothing(tmp_path, host):
    st = _make.stand_tg(tmp_path, host=host, ui=bot(info(BOT_ID)))
    err = _refusal(st.api.adapter_put, "not-a-token-DUMMY-xxxxxxxx")
    assert (err.name, err.data.get("why"), err.data.get("check")) == ("failed", "token", "shape")
    assert "unit.adapter_settle" not in host.ops()


def test_a_shape_refusal_of_the_host_is_a_token_shape_refusal(tmp_path):
    from tests5.kit import FakeHost
    h = FakeHost()
    h.refuse("unit.adapter_put", "invalid", why="shape", path="secret")
    st = _make.stand_tg(tmp_path, host=h, ui=bot(info(BOT_ID)))
    err = _refusal(st.api.adapter_put, TOKEN)
    assert (err.data.get("why"), err.data.get("check")) == ("token", "shape")
    assert st.api.adapter().on is False


def test_a_host_failure_is_an_unavailable_of_the_host_and_the_adapter_stays(tmp_path):
    from tests5.kit import FakeHost
    h = FakeHost()
    h.refuse("unit.adapter_put", "failed", why="write")
    st = _make.stand_tg(tmp_path, host=h, ui=bot(info(BOT_ID)))
    err = _refusal(st.api.adapter_put, TOKEN)
    assert err.name == "unavailable" and err.data.get("via") == "core", "отказ службы хоста подменён"
    assert st.api.adapter().on is False


def test_the_token_goes_neither_into_refusals_nor_into_the_log(tmp_path, host, caplog):
    caplog.set_level(logging.DEBUG)
    st = _make.stand_tg(tmp_path, host=host, ui=bot(info(BOT_ID, ok=False)))
    err = _refusal(st.api.adapter_put, TOKEN)
    secret_part = TOKEN.split(":")[1]
    assert secret_part not in repr(err.data), "токен попал в данные отказа"
    assert secret_part not in caplog.text, "токен попал в журнал"
    assert all(secret_part not in repr(e.fields) for e in st.events.emitted), "токен попал в событие"


# ── без адаптера ─────────────────────────────────────────────────────────────

def test_without_an_adapter_it_is_a_legal_state_and_not_a_refusal(tmp_path):
    st = _make.stand_tg(tmp_path)
    got = st.api.adapter()
    assert got == Adapter(on=False), "сервер «настроить позже» показан сбоем"


def test_adapter_up_remembers_the_bot_that_connected(tmp_path):
    st = _make.stand_tg(tmp_path, ui=bot(info(BOT_ID)))
    st.api.adapter_up()
    got = st.api.adapter()
    assert (got.on, got.number, got.handle) == (True, BOT_ID, f"dummy{BOT_ID}_bot")


def test_adapter_up_of_a_silent_bot_keeps_the_previous_record(tmp_path):
    ui = fake(telegram_api.Ui)
    ui.answer("identity", info(BOT_ID))
    ui.refuse("identity", "unavailable", {"via": "bot"})
    st = _make.stand_tg(tmp_path, ui=ui)
    st.api.adapter_up()
    st.api.adapter_up()
    assert st.api.adapter().number == BOT_ID, "молчащий бот стёр запись о себе"


def test_adapter_off_switches_off_and_says_if_it_was_on(tmp_path, host):
    host.answer("unit.adapter_off", True)
    st = _make.stand_tg(tmp_path, host=host, ui=bot(info(BOT_ID)))
    st.api.adapter_put(TOKEN)
    assert st.api.adapter_off() is True
    assert st.api.adapter().on is False
    assert host.calls_of("unit.adapter_off") == [{"adapter": "telegram"}]


def test_probe_names_the_bot_of_a_token(tmp_path):
    st = _make.stand_tg(tmp_path, ui=bot(info(OLD_ID)))
    got = st.api.probe(TOKEN)
    assert got.id == BOT_ID


def test_probe_without_a_bot_says_no_adapter(tmp_path):
    st = _make.stand_tg(tmp_path)
    err = _refusal(st.api.probe, TOKEN)
    assert (err.name, err.data.get("why")) == ("failed", "no_adapter")


def _refusing_bot(check: str) -> object:
    """Бот на связи, которому Telegram токен не принял (`getme` — `failed{token}`)."""
    ui = fake(telegram_api.Ui)

    def refuse(token: str) -> BotIdentity:
        raise ApiError("failed", {"why": "token", "check": check})
    ui.answer_with("getme", refuse)
    return ui


@pytest.mark.parametrize("check", ["refused", "shape"])
def test_probe_of_a_token_telegram_refused_is_a_token_refusal(tmp_path, check):
    st = _make.stand_tg(tmp_path, ui=_refusing_bot(check))
    err = _refusal(st.api.probe, TOKEN)
    assert (err.name, err.data.get("why"), err.data.get("check")) == ("failed", "token", check)


def test_adapter_put_of_a_token_telegram_refused_writes_nothing(tmp_path, host):
    st = _make.stand_tg(tmp_path, host=host, ui=_refusing_bot("refused"))
    err = _refusal(st.api.adapter_put, TOKEN)
    assert (err.name, err.data.get("why"), err.data.get("check")) == ("failed", "token", "refused")
    assert host.ops() == [] and host.secrets == [], "не принятый Telegram токен ушёл службе хоста"
    assert st.api.adapter().on is False


# ── порт очереди «диалог открыт» ─────────────────────────────────────────────

def test_the_dialog_port_names_the_current_bot_and_none_without_it(tmp_path):
    st = _make.stand_tg(tmp_path, ui=bot(info(BOT_ID)))
    dialog = _make.serves_dialog(st.api)
    assert dialog.adapter() is None, "без адаптера правило «диалог открыт» действует"
    st.api.adapter_up()
    assert dialog.adapter() == f"telegram:{BOT_ID}"


# ── включение по лежащему токену (`adapter_on`) ─────────────────────────────

def _on_host(host):
    """Служба хоста включает часть бота по лежащему файлу: «перезапуск» — привет бота, как у `adapter_put`."""
    def on(adapter: str) -> None:
        for hello in host.restarted:
            hello()
    host.answer_with("unit.adapter_on", on)
    return host


def test_adapter_on_is_open_like_adapter_put_and_only_on_the_server():
    on, put = rule_of(telegram_api.Api.adapter_on), rule_of(telegram_api.Api.adapter_put)
    assert on is not None and put is not None
    assert (on.roles, on.via, on.unclaimed) == (put.roles, put.via, put.unclaimed) == \
        (frozenset({"admin"}), TERMINAL, True), "бота с сохранённым токеном не поднять до первого администратора"
    assert "adapter_on" in telegram_api.SERVED["server"] and "adapter_on" not in telegram_api.SERVED["gateway"]


def test_adapter_on_raises_the_bot_on_the_lying_token_without_changing_it(tmp_path, host):
    st = _make.stand_tg(tmp_path, host=_on_host(host), ui=bot(info(BOT_ID)))
    got = st.api.adapter_on()
    assert (got.on, got.number) == (True, BOT_ID) and st.api.adapter() == got
    assert host.ops() == ["unit.adapter_on", "unit.adapter_settle"], "включение без смены писало токен"
    assert [c["accepted"] for c in host.calls_of("unit.adapter_settle")] == [True]
    assert host.secrets == []


def test_adapter_on_a_token_telegram_refused_is_a_refusal_and_nothing_is_rolled_back(tmp_path, host):
    st = _make.stand_tg(tmp_path, host=_on_host(host), ui=bot(info(BOT_ID, ok=False, why="refused")))
    err = _refusal(st.api.adapter_on)
    assert (err.name, err.data.get("why"), err.data.get("check")) == ("failed", "token", "refused")
    assert host.ops() == ["unit.adapter_on", "unit.adapter_settle"] and st.api.adapter().on is False
    assert [c["accepted"] for c in host.calls_of("unit.adapter_settle")] == [False] and host.secrets == []


def test_adapter_on_a_bot_silent_past_the_term_is_unreachable(tmp_path, host):
    holder: list[object] = []

    def silent() -> AdapterInfo:
        holder[0].shift(hours=1)                         # type: ignore[attr-defined]
        raise ApiError("unavailable", {"via": "bot"})

    ui = fake(telegram_api.Ui)
    ui.answer_with("identity", silent)
    st = _make.stand_tg(tmp_path, host=_on_host(host), ui=ui)
    holder.append(st.clock)
    err = _refusal(st.api.adapter_on)
    assert (err.data.get("why"), err.data.get("check")) == ("token", "unreachable")


def test_adapter_on_without_a_usable_file_says_no_file(tmp_path):
    from awgbot.agent.channels.telegram.model import NO_FILE
    from tests5.kit import FakeHost
    h = FakeHost()
    h.refuse("unit.adapter_on", "failed", why="absent")
    st = _make.stand_tg(tmp_path, host=h, ui=bot(info(BOT_ID)))
    err = _refusal(st.api.adapter_on)
    assert (err.name, err.data.get("why")) == ("failed", NO_FILE)


def test_adapter_on_a_host_failure_is_an_unavailable_of_the_host(tmp_path):
    from tests5.kit import FakeHost
    h = FakeHost()
    h.refuse("unit.adapter_on", "failed", why="restart")
    st = _make.stand_tg(tmp_path, host=h, ui=bot(info(BOT_ID)))
    err = _refusal(st.api.adapter_on)
    assert err.name == "unavailable" and err.data.get("via") == "core"
