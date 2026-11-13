"""Кнопки хода резерва на проводе класса `bot` (настоящий агент в процессе): диалоги переезда, возврата,
«вернуть без …», просьбы вернуть пользователей второго сервера, экран «не ждать», «✍️ Вернуть запись
гостю», карточка гостевого экземпляра — и действия за ними.

- диалоги над агентом — те же тексты, что у прежних сборщиков диалогов (адрес сервера для диалогов
  возврата экран подставляет сам), отказы — те же слова тела; все чтения проходят одной читающей
  транзакцией — ни одно не пишет;
- действия — тела резерва как есть: их кортежи действий уходят исполнителю сборки по порядку, и только
  после этого операция отвечает; отказ тела — `failed{why: refused, said}` с его словами, и тогда
  исполнителю не уходит ничего;
- вторая проверка рычага — словом сервиса доставки: бот второго сервера отвечает — отказ теми же
  словами, рычаг не тронут; не ответил — рычаг идёт;
- возврат записи гостю: без канала — отказ до всего, условия устарели — отказ, слово не ушло — факт
  «только читает» на месте; гость ответил — сколько правок заменено и имя второго сервера;
- права: только администратору, в журнале действий от его `telegram:`, повтор под тем же ключом не
  исполняет второй раз.

Цена ошибки: диалог над агентом говорит не то, что прежний, — администратор не знает, кто меняет запись;
действие отвечает раньше, чем ушло слово паре, — карточка после кнопки показывает прежнее состояние;
отказ тела, после которого действия всё же исполнены, — слово паре при невозможном переезде; рычаг при
живом боте на втором сервере — два бота на один токен; повтор нажатия — второй переезд.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.reserve.move.model import NO_LINK, REFUSED, STALE, Delivery, Rearmed
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.screens import rsvmove as rm_view
from awgbot.bot.texts.reserve import c9wait as ct, guest as gt, section as st_t
from awgbot.common import config
from awgbot.render import timeutil
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import PEER_ADMIN

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

ADMIN = config.ADMIN_ID
USER = 5150
AT = "2026-10-21T03:12:00+05:00"


class _Exec:
    """Исполнитель действий сборки: что ему отдали, по порядку; канал к гостю и ответы гостя — заданные."""

    def __init__(self, *, link: bool = True, reply=None, back: bool = True):
        self.runs: list[list] = []
        self.link, self.reply, self.back = link, reply, back
        self.words: list[dict] = []

    def run(self, actions):
        self.runs.append(list(actions))

    def guest_link(self) -> bool:
        return self.link

    def rearm(self, word):
        self.words.append(dict(word))
        return self.reply

    def back_req(self) -> bool:
        return self.back


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, coro_fn, key: str | None = None):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1].startswith("reserve.")]


@pytest.fixture()
def world(mv, monkeypatch):
    """Основа в паре, второй сервер на связи; администратор, которого знает агент; исполнитель действий
    сборки — записывающий."""
    mv.svc.ensure_admin_client()
    mv.exec = _Exec()
    monkeypatch.setattr(mv.svc.agent.reserve, "executor", mv.exec)
    return mv


def _ago(minutes: float) -> str:
    return timeutil.to_iso(timeutil.shift(timeutil.now(), -minutes * 60))


def _gone(svc, minutes: float = 11) -> None:
    """Мои пользователи у второго сервера, а он не на связи `minutes` минут."""
    rm.go_away(svc, kind="dead")
    svc.db.set_state("last_server_ok", "0")
    svc.rsv_update("rsv_peer_state", session=False, down_since=_ago(minutes))


def _read_only(svc) -> None:
    """У меня пользователи второго сервера, его гостевой экземпляр только читает, второй сервер недоступен."""
    svc.reserve_set_in("serving", taken_at=AT)
    svc.reserve_guest_ro_in({"e": 7, "at": AT})
    svc._lv.state = "down"


def _c9(svc, *, moved: int = 0) -> None:
    svc.rsv_put("rsv_c9", {"e": 4, "F": 10, "upto": 10 + moved, "moved": moved, "disputed": [], "total": 0,
                           "at": timeutil.now_iso(), "at_ts": timeutil.now().timestamp() - 400, "k": "33" * 32})


async def _refused(uid: int, coro_fn, key: str | None = None) -> ApiError:
    with pytest.raises(ApiError) as e:
        await _as(uid, coro_fn, key)
    return e.value


# ── диалоги над агентом — прежние тексты ────────────────────────────────────

@pytest.mark.parametrize("automatic", [False, True], ids=["manual", "automatic"])
async def test_the_move_dialog_is_the_former_dialog(world, automatic):
    svc = world.svc
    if automatic:
        rm.automatic(svc)
    ask = await _as(ADMIN, _client(svc).reserve.move_ask)
    assert ask.why == ""
    assert st_t.move_dialog(rm_view.move_dict(ask)) == st_t.move_dialog(svc.reserve_move_dialog_data())


async def test_the_move_dialog_counts_the_votes_when_the_server_is_fenced(world, monkeypatch):
    svc = world.svc
    monkeypatch.setattr(svc, "reserve_quorum_count", lambda: {"role": "fenced", "y": 1, "v": 3}, raising=False)
    ask = await _as(ADMIN, _client(svc).reserve.move_ask)
    text = st_t.move_dialog(rm_view.move_dict(ask))
    assert "видят 1 из 3" in text and text == st_t.move_dialog(svc.reserve_move_dialog_data())


async def test_the_move_dialog_refuses_with_the_reason_of_the_body(world):
    svc = world.svc
    svc.rsv_update("rsv_peer_state", session=False)
    ask = await _as(ADMIN, _client(svc).reserve.move_ask)
    assert ask.why and ask.why == svc.reserve_move_check() and ask.name == ""


async def test_the_return_dialog_is_the_former_dialog_with_the_address_of_the_screen(world):
    svc = world.svc
    agent = _client(svc)
    ask = await _as(ADMIN, agent.reserve.return_ask)
    assert ask.why == svc.reserve_return_check() == "пользователи не у резерва"
    rm.go_away(svc)
    ask = await _as(ADMIN, agent.reserve.return_ask)
    assert ask.why == ""
    own = svc.reserve_own_ip()
    assert st_t.return_dialog(rm_view.return_dict(ask, own)) == st_t.return_dialog(svc.reserve_return_dialog_data())


@pytest.mark.parametrize("automatic", [False, True], ids=["manual", "automatic"])
async def test_the_force_dialog_is_the_former_dialog(world, automatic):
    svc = world.svc
    _gone(svc)
    if automatic:
        rm.automatic(svc)
    ask = await _as(ADMIN, _client(svc).reserve.force_ask)
    assert ask.why == ""
    own = svc.reserve_own_ip()
    assert st_t.force_dialog(rm_view.force_dict(ask, own)) == st_t.force_dialog(svc.reserve_force_dialog_data())


async def test_the_force_dialog_names_the_votes_seeing_the_bot_on_the_reserve(world, monkeypatch):
    svc = world.svc
    _gone(svc)
    monkeypatch.setattr(svc, "reserve_quorum_back_view", lambda: {"y": 2, "no": 1, "v": 3, "known": True},
                        raising=False)
    ask = await _as(ADMIN, _client(svc).reserve.force_ask)
    text = st_t.force_dialog(rm_view.force_dict(ask, svc.reserve_own_ip()))
    assert "видят 2 из 3" in text and text == st_t.force_dialog(svc.reserve_force_dialog_data())


async def test_the_evict_dialog_reads_the_check_and_the_name(world):
    svc = world.svc
    agent = _client(svc)
    ask = await _as(ADMIN, agent.reserve.evict_ask)
    assert (ask.why, ask.name) == (svc.reserve_evict_check(), "Beta") and "здесь нет" in ask.why
    svc.reserve_set_in("serving", taken_at=AT)
    assert (await _as(ADMIN, agent.reserve.evict_ask)).why == ""


async def test_the_wait_screen_is_the_former_screen(world):
    svc = world.svc
    agent = _client(svc)
    v = await _as(ADMIN, agent.reserve.c9_wait)
    assert v.mark is None and ct.screen_text(rm_view.c9_dict(v.mark), v.name) == ct.screen_text({}, "Beta")
    _c9(svc, moved=3)
    svc._lv.state = "down"
    v = await _as(ADMIN, agent.reserve.c9_wait)
    assert v.mark is not None and v.mark.moved == 3
    assert ct.screen_text(rm_view.c9_dict(v.mark), v.name) == ct.screen_text(svc.reserve_c9_wait_view(), "Beta")


async def test_the_rearm_dialog_reads_the_fact_and_its_price(world):
    svc = world.svc
    agent = _client(svc)
    assert (await _as(ADMIN, agent.reserve.rearm_ask)).ok is False, "приёма нет — кнопка устарела"
    _read_only(svc)
    ask = await _as(ADMIN, agent.reserve.rearm_ask)
    assert (ask.ok, ask.name, ask.at, ask.tg) == (True, "Beta", AT, False)
    svc.rsv_update("rsv_in", webhook_foreign=True)
    assert (await _as(ADMIN, agent.reserve.rearm_ask)).tg is True


async def test_the_guest_card_is_the_former_card(world, monkeypatch):
    svc = world.svc
    monkeypatch.setattr(config, "GUEST", True)
    svc.guest_state_in({"name": "Бета", "own_name": "Альфа", "since": AT, "return": "button",
                        "primary": {"status": "alive", "healthy": True, "can_return": True, "since": AT}})
    card = await _as(ADMIN, _client(svc).reserve.guest_card)
    old = svc.guest_screen_data()
    assert card.can_return is True and card.record == old["record"]
    assert gt.card_text(rm_view.guest_dict(card)) == gt.card_text(old)
    assert gt.settings_text(rm_view.guest_dict(card)) == gt.settings_text(old)
    assert gt.return_dialog(rm_view.guest_dict(card, own_ip=old["own_ip"])) == gt.return_dialog(old)


async def test_every_read_of_the_buttons_goes_in_one_reading_transaction(world):
    """Пачка — одна читающая транзакция, запись в ней — отказ: свой адрес сервера (резолв запоминается)
    ни одно чтение не берёт."""
    svc = world.svc
    svc.__dict__.pop("_rsv_own_ip", None)
    svc.rsv_update("rsv_dns", own_last="", own_last_host="")
    world.dns.system[rc.HOST_A] = [rm.OWN_IP]
    _gone(svc)
    _c9(svc)
    agent = _client(svc)
    got = await _as(ADMIN, lambda: agent.batch(
        agent.reserve.move_ask.call(), agent.reserve.return_ask.call(), agent.reserve.force_ask.call(),
        agent.reserve.evict_ask.call(), agent.reserve.c9_wait.call(), agent.reserve.rearm_ask.call(),
        agent.reserve.guest_card.call()))
    assert got[2].why == "" and got[2].name == "Beta"


# ── действия: тело, затем исполнитель ───────────────────────────────────────

async def test_the_move_starts_once_per_key_and_answers_the_live_message(world):
    svc = world.svc
    agent = _client(svc)
    live = await _as(ADMIN, lambda: agent.reserve.move(ADMIN, 77), key="press-1")
    assert (live.state, live.step, live.name) == ("leaving", "pkg", "Beta")
    assert st_t.move_live(rm_view.live_dict(live)).startswith("⏳ <b>Перевод пользователей на")
    assert svc.rsv_get("rsv_out")["msg"] == [ADMIN, 77], "сообщение хода не запомнено — такты не смогут его править"
    started = svc.rsv_get("rsv_out")["started_at"]
    again = await _as(ADMIN, lambda: agent.reserve.move(ADMIN, 77), key="press-1")      # повтор того же нажатия
    assert again == live and svc.rsv_get("rsv_out")["started_at"] == started
    e = await _refused(ADMIN, lambda: agent.reserve.move(ADMIN, 78), key="press-2")
    assert (e.name, e.data["why"], e.data["said"]) == ("failed", REFUSED, "пользователи уже не на этом сервере")
    rows = [r for r in _journal(svc) if r[1] == "reserve.move"]
    assert rows == [(f"telegram:{ADMIN}", "reserve.move", "ok"), (f"telegram:{ADMIN}", "reserve.move", "failed")], rows


async def test_the_return_hands_the_actions_of_the_body_to_the_executor(world):
    svc = world.svc
    agent = _client(svc)
    e = await _refused(ADMIN, agent.reserve.return_start)
    assert e.data == {"why": REFUSED, "said": "пользователи не у резерва"} and world.exec.runs == []
    rm.go_away(svc)
    await _as(ADMIN, agent.reserve.return_start)
    assert svc.reserve_out() == "returning" and svc.rsv_get("rsv_out")["return_why"] == "button"
    assert world.exec.runs == [[("send", "back_req", {}), ("live",)]]


async def test_the_lever_is_refused_while_the_bot_on_the_reserve_answers(world):
    svc = world.svc
    _gone(svc)
    rm.automatic(svc)
    agent = _client(svc)
    e = await _refused(ADMIN, lambda: agent.reserve.force(Delivery(addressed=True, pending=1)))
    assert e.data["said"] == "гостевой экземпляр на «Beta» отвечает в Telegram — верни пользователей обычным путём"
    assert not svc.rsv_get("rsv_out").get("await_merge") and world.dns.sets == [] and world.exec.runs == []


@pytest.mark.parametrize("seen", [None, Delivery(addressed=False, pending=0),
                                  Delivery(addressed=True, pending=12, error_at=int(timeutil.now().timestamp()) - 60)],
                         ids=["no-answer", "no-hook", "failing"])
async def test_the_lever_goes_when_the_delivery_does_not_say_the_reserve_answers(world, seen):
    svc = world.svc
    _gone(svc)
    rm.automatic(svc)
    await _as(ADMIN, lambda: _client(svc).reserve.force(seen))
    assert svc.rsv_get("rsv_out").get("await_merge") is True and world.dns.sets == [rm.OWN_IP]
    assert world.exec.runs == [[("take_home",)]]


async def test_the_lever_impossible_is_refused_by_the_body(world):
    e = await _refused(ADMIN, lambda: _client(world.svc).reserve.force(None))
    assert e.data == {"why": REFUSED, "said": "пользователи не у резерва"} and world.exec.runs == []


async def test_the_evict_checks_again_and_asks_the_primary(world):
    svc = world.svc
    agent = _client(svc)
    e = await _refused(ADMIN, agent.reserve.evict)
    assert "здесь нет" in e.data["said"] and world.exec.runs == []
    svc.reserve_set_in("serving", taken_at=AT)
    await _as(ADMIN, agent.reserve.evict)
    assert world.exec.runs == [[("send", "evict", {})]]


async def test_the_pult_give_without_the_pult_is_refused_by_the_body(world):
    e = await _refused(ADMIN, _client(world.svc).reserve.pult_give)
    assert e.data == {"why": REFUSED, "said": world.svc.reserve_pult_give_check()} and world.exec.runs == []


async def test_the_wait_mark_drops_once_and_refuses_while_the_reserve_carries_the_bot(world):
    svc = world.svc
    agent = _client(svc)
    assert await _as(ADMIN, agent.reserve.c9_drop) is False, "отметки нет — снимать нечего"
    _c9(svc)
    svc.rsv_update("rsv_peer_state", inn="serving")
    e = await _refused(ADMIN, agent.reserve.c9_drop)
    assert "управляет ботом" in e.data["said"] and svc.rsv_get("rsv_c9")
    svc.rsv_update("rsv_peer_state", inn="idle")
    svc._lv.state = "down"
    assert await _as(ADMIN, agent.reserve.c9_drop) is True
    assert not svc.rsv_get("rsv_c9") and "reserveJournal_wait_dropped" in " ".join(rm.told_names(svc))
    assert world.exec.runs == [], "сводки тело отдаёт событиями — исполнителю нечего"


async def test_the_rearm_needs_the_link_first_and_keeps_the_fact_when_the_word_is_lost(world):
    svc = world.svc
    _read_only(svc)
    agent = _client(svc)
    world.exec.link = False
    e = await _refused(ADMIN, agent.reserve.rearm)
    assert e.data == {"why": NO_LINK} and svc.reserve_guest_ro_view() and world.exec.words == []
    world.exec.link, world.exec.reply = True, None
    e = await _refused(ADMIN, agent.reserve.rearm)
    assert e.data == {"why": NO_LINK} and len(world.exec.words) == 1
    assert svc.reserve_guest_ro_view() == {"e": 7, "at": AT}, "слово не ушло, а факт снят"


async def test_the_rearm_is_stale_when_the_conditions_changed(world):
    svc = world.svc
    _read_only(svc)
    svc._lv.state = "ok"
    e = await _refused(ADMIN, _client(svc).reserve.rearm)
    assert e.data == {"why": STALE} and world.exec.words == []


async def test_the_rearm_answers_the_superseded_and_the_name_of_the_pair(world):
    svc = world.svc
    _read_only(svc)
    world.exec.reply = {"superseded": 2}
    got = await _as(ADMIN, _client(svc).reserve.rearm)
    assert got == Rearmed(superseded=2, name="Beta") and not svc.reserve_guest_ro_view()
    assert world.exec.words and world.exec.words[0].get("rearm")


async def test_the_guest_asks_the_reserve_bot_to_return(world):
    agent = _client(world.svc)
    await _as(ADMIN, agent.reserve.guest_back)
    world.exec.back = False
    e = await _refused(ADMIN, agent.reserve.guest_back)
    assert e.data == {"why": NO_LINK}


# ── права ────────────────────────────────────────────────────────────────────

OPS = ("move_ask", "return_ask", "force_ask", "evict_ask", "c9_wait", "rearm_ask", "guest_card", "return_start",
       "evict", "pult_give", "c9_drop", "rearm", "guest_back")


@pytest.mark.parametrize("uid", [USER, PEER_ADMIN], ids=["user", "peer-admin"])
@pytest.mark.parametrize("op", OPS)
async def test_only_the_admin_presses_the_buttons(world, make_active_client, uid, op):
    make_active_client(name="Пользователь", tg_id=USER)
    e = await _refused(uid, getattr(_client(world.svc).reserve, op))
    assert (e.name, e.data.get("why")) == ("denied", "role"), e
    assert world.exec.runs == [] and world.svc.reserve_out() == "home"


@pytest.mark.parametrize("uid", [USER, PEER_ADMIN], ids=["user", "peer-admin"])
async def test_only_the_admin_starts_the_move_and_the_lever(world, make_active_client, uid):
    make_active_client(name="Пользователь", tg_id=USER)
    agent = _client(world.svc)
    for call in (lambda: agent.reserve.move(uid, 5), lambda: agent.reserve.force(None)):
        e = await _refused(uid, call)
        assert (e.name, e.data.get("why")) == ("denied", "role"), e
    assert world.svc.reserve_out() == "home"


async def test_an_assembly_without_the_executor_says_so_in_the_journal(world, monkeypatch, caplog):
    """Сборка без процесса бота (исполнителя нет): тело идёт, действия не исполняются — строкой журнала,
    а не тихо."""
    svc = world.svc
    monkeypatch.setattr(svc.agent.reserve, "executor", None)
    rm.go_away(svc)
    with caplog.at_level("WARNING", logger="awgbot.agent.reserve"):
        await _as(ADMIN, _client(svc).reserve.return_start)
    assert svc.reserve_out() == "returning"
    assert any("исполнителя действий в этой сборке нет" in r.getMessage() for r in caplog.records), caplog.text
