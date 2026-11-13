"""Кнопки набора обновлений на подставном агенте: диспетчер общих разделов сервера, макет Bot API,
хранилище бота во временном каталоге — без базы агента и службы хоста.

- «⬆️ Обновить до vX» — одна пачка от нажавшего (что известно о цели, идёт ли ход, план к цели с
  кнопки); диалог — по плану агента; ход идёт, цель сменилась, цели нет, цель сейчас недоступна —
  всплывашка, диалога нет;
- «⬆️ Обновить» — сначала проверка выпусков, затем начало хода и номер живого сообщения хода —
  действиями под ключом события; GitHub не ответил — хода не начинали; отказ хода — словами;
  повтор нажатия, на который агент отдал прежний исход, второго живого сообщения не рисует;
- «🔁 Повторить» — повтор хода действием агента; хода нет — только такт, живого сообщения нет;
- «Не уведомлять» и тумблер — заглушка уведомлений у агента;
- «🔁 Повторить» под уведомлением о неудачном догоне — действие агента и такт; отказ — словами.

Цена ошибки: кнопка, которая начинает ход мимо агента, — обновление всех хостов без прав и журнала;
второе живое сообщение на повтор нажатия никто не правит — администратор смотрит на застывший ход.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from aiogram import Router

from awgbot.agent.access.model import Who
from awgbot.agent.reserve import model as rm
from awgbot.agent.updates import model as um
from awgbot.bot import sections, store, texts
from awgbot.bot.agent import AgentClient, scope
from awgbot.bot.callbacks import NoteCB, UpdateCB
from awgbot.bot.handlers import fleet as live
from awgbot.bot.handlers import fleetacts, reply_commands
from awgbot.bot.roles import MAIN
from awgbot.bot.screens import fleet as view
from awgbot.bot.texts import fleet as ft
from awgbot.bot.texts import fleetwords, refusals
from awgbot.proto.errors import ApiError
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent, fill
from tests.fakeagent_samples import ADMIN, ADMIN_TG

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{ADMIN_TG}"
TAG = "v5.1.0"


class Legacy:
    """Прежний слой — то, что кнопкам набора ещё нужно мостом: текст живого сообщения хода и окна итога."""

    bot_username = ""

    def __init__(self, base: Path) -> None:
        self.db = type("Db", (), {"path": str(base)})()
        self.seen: list[str] = []

    def fleet_run_plan(self) -> dict:
        self.seen.append("fleet_run_plan")
        return {"run": {"state": "running", "tag": TAG, "steps": []}, "gateways": [], "server": "v5.0.0"}

    def pop_update_reports(self) -> list:
        self.seen.append("pop_update_reports")
        return []


@pytest.fixture()
def fake():
    f = FakeAgent("client")
    f.answer("access.whoami", Who(actor=ACTOR, participant=ADMIN, roles=["admin"], profile=None, holder=None,
                                  held=[], name="A"))
    return f


@pytest.fixture()
def ticks(monkeypatch):
    """Такт набора после кнопки — мостом прежнего слоя: здесь только счёт вызовов."""
    seen: list[bool] = []

    async def tick() -> None:
        seen.append(True)
    monkeypatch.setattr(live, "tick", tick)
    return seen


def _chat(fake: FakeAgent, tmp_path: Path, *routers) -> tuple[Chat, Legacy]:
    old = Legacy(tmp_path / "bot.db")
    dp = dispatcher(AgentClient.connect(fake), *(routers or (sections.make_router(MAIN),)), role="admin",
                    store=store.of(old))
    dp["services"] = old
    return Chat(dp, ADMIN_TG), old


def _notes() -> Router:
    """Кнопки уведомлений — обработчиком на своём роутере (модульный роутер подключается к диспетчеру раз)."""
    r = Router()
    r.callback_query(NoteCB.filter())(reply_commands.on_note_action)
    return r


def _ops(fake: FakeAgent) -> list[str]:
    return [s.op for s in fake.calls if s.op != "access.whoami"]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast is not None]


def _plan(**given) -> um.FleetPlan:
    gws = [fill(um.FleetGw, slot=1, name="NASPi", version="5.0.0", online=True, want="5.1.0"),
           fill(um.FleetGw, slot=2, name="Pi4", version="5.0.0", online=False, want="5.1.0")]
    return fill(um.FleetPlan, **{"release": "v5.0.0", "tag": TAG, "server": "v5.0.0", "settled": True,
                                 "gateways": gws, **given})


def _said(op: str, why: str, **data: object) -> str:
    found = refusals.said("failed", {"why": why, **data}, op)
    assert found is not None
    return found.text


# ── диалог ───────────────────────────────────────────────────────────────────

async def test_the_dialog_is_one_batch_of_the_presser_and_follows_the_agent_plan(fake, tmp_path):
    shift = rm.AfterVersion(out=True, inn=False, line=False, back=False, peer="Beta", version="5.1.0", floor="5.0.0",
                            peer_version="5.0.0", peer_floor="5.0.0")
    plan = _plan(needs_gw=True, needs_gw_ver="v5.1.0", pair_after=shift)
    fake.answer("updates.state", fill(um.UpdatesState, target=TAG))
    fake.answer("updates.fleet_plan", plan)
    chat, _old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="install", tag=TAG))
    assert _ops(fake) == ["updates.state", "updates.fleet_running", "updates.fleet_plan"]
    assert {s.actor for s in fake.calls} == {ACTOR}
    assert fake.calls[-1].args == {"target": TAG}
    edit = [c for c in chat.calls if c.head.startswith("= edit")][-1]
    assert edit.body == ft.fleet_confirm(view.dialog(plan))
    assert fleetwords.pair_after(shift) in edit.body.replace("&quot;", '"')
    assert fake.acts == [], "диалог что-то сделал"


@pytest.mark.parametrize("case", ["running", "changed", "nothing", "blocked"])
async def test_the_dialog_refuses_with_a_toast_and_draws_nothing(fake, tmp_path, case):
    block = um.Blocked(why="migration_generation", tag=TAG, generation=2, release_generation=3)
    state = {"running": fill(um.UpdatesState, target=TAG), "changed": fill(um.UpdatesState, target="v5.2.0"),
             "nothing": fill(um.UpdatesState), "blocked": fill(um.UpdatesState, target=TAG, blocked=block)}[case]
    want = {"running": ft.UPDATE_RUNNING_TOAST, "changed": texts.UPDATE_TARGET_CHANGED_TOAST,
            "nothing": texts.UPDATE_NOTHING, "blocked": texts.update_blocked_toast(fleetwords.blocked(block))}[case]
    fake.answer("updates.state", state)
    fake.answer("updates.fleet_running", case == "running")
    chat, _old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="install", tag=TAG))
    assert _toasts(chat) == [want]
    assert not [c for c in chat.calls if c.head.startswith(("= edit", "+ send"))]


async def test_a_tag_longer_than_the_contract_asks_the_plan_without_a_target(fake, tmp_path):
    fake.answer("updates.state", fill(um.UpdatesState, target=TAG))
    chat, _old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="install", tag="v" + "9" * view.TAG_MAX))
    assert fake.calls[-1].op == "updates.fleet_plan" and fake.calls[-1].args == {"target": ""}
    assert _toasts(chat) == [texts.UPDATE_TARGET_CHANGED_TOAST]


# ── «⬆️ Обновить» ────────────────────────────────────────────────────────────

async def test_go_checks_then_starts_and_keeps_the_live_message_at_the_agent(fake, tmp_path, ticks):
    fake.answer("updates.fleet_plan", _plan(run=fill(um.FleetRun, state="running", tag=TAG)))
    chat, old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="go", tag=TAG))
    acts = [(a.op, a.actor, a.outcome) for a in fake.acts]
    assert acts == [("updates.check", ACTOR, "ok"), ("updates.fleet_start", ACTOR, "ok"),
                    ("updates.fleet_message_put", ACTOR, "ok")]
    keys = [a.idem for a in fake.acts]
    assert all(keys) and len(set(keys)) == 3, keys
    assert fake.acts[1].args == {"tag": TAG}
    sent = [c for c in chat.calls if c.head.startswith("+ send")]
    assert len(sent) == 1 and sent[0].body.startswith(f"⏳ <b>Обновление до {TAG}</b>")
    put = fake.acts[2].args
    assert put["chat"] == ADMIN_TG and f"#{put['message']}" in sent[0].head
    assert old.seen == ["pop_update_reports", "fleet_run_plan"] and ticks == [True]
    assert _toasts(chat) == [texts.UPDATE_STARTING]


async def test_go_without_github_starts_nothing(fake, tmp_path, ticks):
    fake.answer("updates.check", um.Checked(target=None, failed=True))
    chat, _old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="go", tag=TAG))
    assert [a.op for a in fake.acts] == ["updates.check"]
    assert _toasts(chat) == [texts.UPDATE_CHECK_FAILED_TOAST] and ticks == []


@pytest.mark.parametrize("why, data", [("links", {}), ("reserve_waiting", {"wait": "journal", "peer": "Beta"}),
                                       ("reserve_away", {"peer": "Beta"})])
async def test_a_refused_start_is_a_toast_in_the_former_words(fake, tmp_path, ticks, why, data):
    fake.refuse("updates.fleet_start", "failed", {"why": why, **data})
    chat, _old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="go", tag=TAG))
    assert _toasts(chat) == [_said("updates.fleet_start", why, **data)]
    assert not [c for c in chat.calls if c.head.startswith("+ send")] and ticks == []


async def test_a_replayed_press_draws_no_second_live_message(fake, tmp_path, ticks):
    """Агент отдал прежний исход начала хода, а у хода уже есть живое сообщение — как прежде на второе
    нажатие: «ход уже идёт»."""
    run = fill(um.FleetRun, state="running", tag=TAG, message=um.MessageRef(chat=ADMIN_TG, message=7))
    fake.answer("updates.fleet_plan", _plan(run=run))
    chat, _old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="go", tag=TAG))
    assert [a.op for a in fake.acts] == ["updates.check", "updates.fleet_start"]
    assert _toasts(chat) == [ft.UPDATE_RUNNING_TOAST]
    assert not [c for c in chat.calls if c.head.startswith("+ send")] and ticks == []


# ── «🔁 Повторить» ───────────────────────────────────────────────────────────

async def test_retry_without_a_run_only_ticks(fake, tmp_path, ticks):
    chat, old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="retry"))
    assert [(a.op, a.actor) for a in fake.acts] == [("updates.fleet_retry", ACTOR)]
    assert _ops(fake)[-1] == "updates.fleet_running"
    assert _toasts(chat) == [texts.UPDATE_STARTING] and ticks == [True] and old.seen == []


async def test_retry_with_a_new_run_draws_the_live_message(fake, tmp_path, ticks):
    fake.answer("updates.fleet_running", True)
    chat, old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="retry"))
    assert [a.op for a in fake.acts] == ["updates.fleet_retry", "updates.fleet_message_put"]
    assert len([c for c in chat.calls if c.head.startswith("+ send")]) == 1 and ticks == [True]


async def test_a_refused_retry_is_a_toast(fake, tmp_path, ticks):
    fake.refuse("updates.fleet_retry", "failed", {"why": "changed"})
    chat, _old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="retry"))
    assert _toasts(chat) == [texts.UPDATE_TARGET_CHANGED_TOAST] and ticks == []


class _Press:
    """Нажатие без Telegram: всплывашки записываются."""

    def __init__(self) -> None:
        self.toasts: list[str] = []

    async def answer(self, text: str = "", **kw) -> None:
        self.toasts.append(text)


async def test_a_refusal_without_words_goes_up(fake):
    fake.refuse("updates.fleet_retry", "failed", {"why": "conflict"})
    press = _Press()
    with scope(ACTOR, "1:2:x"):
        with pytest.raises(ApiError):
            await fleetacts.retry(press, AgentClient.connect(fake), None)
    assert press.toasts == [], "отказ без слов сказан всплывашкой, а не ушёл наверх"


# ── уведомления ──────────────────────────────────────────────────────────────

async def test_mute_on_the_notification_is_an_act_of_the_presser(fake, tmp_path):
    chat, _old = _chat(fake, tmp_path)
    await chat.press(UpdateCB(action="mute"))
    assert [(a.op, a.actor, a.args) for a in fake.acts] == [("updates.mute", ACTOR, {"on": True})]
    assert _toasts(chat) == [texts.UPDATES_MUTED_TOAST]


@pytest.mark.parametrize("muted", [True, False])
async def test_the_toggle_reads_the_mute_at_the_agent_and_flips_it(fake, muted):
    fake.answer("updates.state", fill(um.UpdatesState, muted=muted))
    press = _Press()
    with scope(ACTOR, "1:3:y"):
        await fleetacts.toggle_mute(press, AgentClient.connect(fake))
    assert _ops(fake) == ["updates.state", "updates.mute"]
    assert fake.acts[-1].args == {"on": not muted}
    assert press.toasts == [texts.updates_notify_toast(enabled=muted)]


@pytest.mark.parametrize("why", ["fenced", "running", "nothing"])
async def test_the_gateway_retry_refusals_are_the_former_toasts(fake, tmp_path, ticks, why):
    fake.refuse("updates.fleet_gw_retry", "failed", {"why": why})
    chat, _old = _chat(fake, tmp_path, _notes())
    await chat.press(NoteCB(kind="gw_retry", ref=1))
    assert _toasts(chat) == [_said("updates.fleet_gw_retry", why)] and ticks == []


async def test_the_gateway_retry_goes_to_the_agent_and_ticks(fake, tmp_path, ticks):
    chat, _old = _chat(fake, tmp_path, _notes())
    await chat.press(NoteCB(kind="gw_retry", ref=2))
    assert [(a.op, a.actor, a.args) for a in fake.acts] == [("updates.fleet_gw_retry", ACTOR, {"slot": 2})]
    assert ticks == [True]


async def test_a_slot_out_of_the_contract_is_nothing_to_retry(fake, tmp_path, ticks):
    chat, _old = _chat(fake, tmp_path, _notes())
    await chat.press(NoteCB(kind="gw_retry", ref=99))
    assert fake.acts == [] and ticks == []
    assert _toasts(chat) == [_said("updates.fleet_gw_retry", "nothing")]
