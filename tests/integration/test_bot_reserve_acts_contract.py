"""Действия раздела «🛟 Резерв» на проводе класса `bot` (настоящий агент в процессе): тумблеры, рычаг,
аварийный код, «🌐 DNS-запись», приглашение, код сопряжения, отмена, принятие, удаление пары.

- каждое действие — в журнале действий от `telegram:` администратора; повтор под тем же ключом второй
  раз не исполняется; секрет (аварийный код, строка приглашения) повтору не отдаётся — `shown_once`;
- строка приглашения и аварийный код не попадают ни в журнал действий, ни в строки журнала процесса
  (аргументом строка уходит в разбор и подключение, ответом — в выпуск и показ кода);
- шаги канала пары идут портом `pair_steps`: слово `st` после готовности (без ожидания), шаг по итогу
  кода, закрытие при отмене, «gone» до снятия пары и канал прочь после; отказ удаления — без «gone»;
- отказы тел — кодом со словами тела; права — администратору: пользователю и администратору второго
  сервера — `denied{role}`.

Цена ошибки: строка приглашения с закрытым ключом линка в журнале действий или в журнале процесса — ключ
линка у всякого, кто читает журнал; аварийный код повтором нажатия отдан второй раз; «gone» ушло, а пара
здесь не снята — пара половиной; повтор нажатия «Пригласить» выпускает второе приглашение и рвёт первое.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent import serve
from awgbot.agent.reserve.acts.model import FOREIGN, GONE, NO_CODE, SAID
from awgbot.agent.reserve.model import NO_PAIR
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.common import config, settings
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import PEER_ADMIN, Acceptor, Inviter

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

ADMIN = config.ADMIN_ID
USER = 5150


class Steps:
    """Порт шагов канала пары — журнал вызовов."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def ensure(self) -> bool:
        self.calls.append(("ensure",))
        return True

    def send(self, kind, body, *, wait):
        self.calls.append(("send", kind, wait))
        return True

    def accepted(self) -> None:
        self.calls.append(("accepted",))

    def wrong(self, left) -> None:
        self.calls.append(("wrong", left))

    def close(self, why, notify) -> None:
        self.calls.append(("close", why, notify))

    def wake(self) -> None:
        self.calls.append(("wake",))

    def shutdown(self) -> None:
        self.calls.append(("shutdown",))


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, coro_fn, key: str | None = None):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


def _journal(services) -> list[tuple]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT at, actor, op, target, outcome, req FROM action_log ORDER BY id")]


def _rows(services, op: str) -> list[tuple]:
    return [(r[1], r[4]) for r in _journal(services) if r[2] == op]


@pytest.fixture()
def steps(services, monkeypatch) -> Steps:
    s = Steps()
    monkeypatch.setattr(services, "pair_steps", s, raising=False)
    return s


@pytest.fixture()
def world(mv, steps):
    """Основа в паре с «Beta»; администратор, которого знает агент."""
    mv.svc.ensure_admin_client()
    return mv


@pytest.fixture()
def alone(services, rsv, steps):
    """Сервер без пары, готов быть резервом."""
    services.ensure_admin_client()
    return services


# ── тумблеры и рычаг ─────────────────────────────────────────────────────────

async def test_readiness_on_starts_the_zone_tools_and_queues_the_st_word(alone, steps, monkeypatch):
    settings.set_value("reserve.ready", False)
    monkeypatch.setattr(alone, "reserve_tools_ensure", lambda: "ставлю dnsmasq")
    got = await _as(ADMIN, lambda: _client(alone).reserve.ready_put(True), key="press-1")
    assert (got.tools, got.busy) == ("ставлю dnsmasq", "")
    assert settings.get_bool("reserve.ready", False) is True
    assert steps.calls == [("send", "st", False)], "слово st второй стороне ждёт ответа человеку или не ушло"
    assert _rows(alone, "reserve.ready_put") == [(f"telegram:{ADMIN}", "ok")]


async def test_readiness_off_says_what_is_running_and_installs_nothing(world, monkeypatch):
    svc = world.svc
    svc.reserve_set_in("taking")
    monkeypatch.setattr(svc, "reserve_tools_ensure", lambda: pytest.fail("выключение поставило пакеты"))
    got = await _as(ADMIN, lambda: _client(svc).reserve.ready_put(False))
    assert got.busy and not got.tools and settings.get_bool("reserve.ready", True) is False


async def test_the_toggles_read_what_the_buttons_ask(world):
    svc = world.svc
    t = await _as(ADMIN, _client(svc).reserve.toggles)
    assert (t.paired, t.peer, t.ready, t.unpair_why) == (True, "Beta", True, "")
    assert t.rf_peer_use is None and t.dns_set is False
    svc.reserve_set_out("away")
    t = await _as(ADMIN, _client(svc).reserve.toggles)
    assert "сначала верни" in t.unpair_why


@pytest.mark.parametrize("now, offered", [(True, True), (False, False)])
async def test_gateways_for_the_reserve_off_recount_the_consent_only_from_the_dialog(world, monkeypatch, now, offered):
    svc = world.svc
    calls: list[int] = []
    monkeypatch.setattr(svc, "reserve_rfpeer_offer_now", lambda: calls.append(1))
    await _as(ADMIN, lambda: _client(svc).reserve.rf_mine_put(False, now=now))
    assert settings.get_bool("reserve.rf_via_mine", True) is False and bool(calls) is offered


async def test_the_return_lever_writes_the_mode(world):
    svc = world.svc
    await _as(ADMIN, lambda: _client(svc).reserve.return_put(False))
    assert svc.reserve_card_view()["ret_immediate"] is False
    await _as(ADMIN, lambda: _client(svc).reserve.return_put(True))
    assert svc.reserve_card_view()["ret_immediate"] is True


# ── аварийный код ────────────────────────────────────────────────────────────

async def test_the_code_is_shown_once_and_stays_out_of_every_journal(world, caplog):
    svc = world.svc
    caplog.set_level(logging.DEBUG)
    agent = _client(svc)
    got = await _as(ADMIN, agent.reserve.code_show, key="press-code")
    assert got.code and got.code == svc.reserve_code() and got.why == ""
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, agent.reserve.code_show, key="press-code")          # повтор того же нажатия
    assert (e.value.name, e.value.data.get("why")) == ("failed", "shown_once")
    assert not svc.reserve_keys().get("code_shown_at"), "показ отмечен до сообщения с кодом"
    await _as(ADMIN, agent.reserve.code_shown)
    assert svc.reserve_keys().get("code_shown_at")
    assert got.code not in repr(_journal(svc)) and got.code not in caplog.text


async def test_a_new_code_changes_the_generation_and_says_why(world):
    svc = world.svc
    before = svc.reserve_code()
    got = await _as(ADMIN, _client(svc).reserve.code_renew)
    assert got.code == svc.reserve_code() != before and svc.reserve_keys()["m_gen"] == 2
    assert got.why == "по кнопке «🔄 Сменить код»" == svc.reserve_keys()["regenerated_why"]


async def test_without_a_pair_there_is_no_code_to_show_or_renew(alone):
    agent = _client(alone)
    for op, why in ((agent.reserve.code_show, NO_CODE), (agent.reserve.code_renew, NO_PAIR),
                    (agent.reserve.code_mail, NO_CODE)):
        with pytest.raises(ApiError) as e:
            await _as(ADMIN, op)
        assert (e.value.name, e.value.data.get("why")) == ("failed", why)


async def test_the_code_letter_refused_by_the_mail_is_a_code_with_its_words(world):
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, _client(world.svc).reserve.code_mail)              # ящик не подключён
    assert (e.value.name, e.value.data.get("why")) == ("failed", "mail") and e.value.data.get("detail")


# ── «🌐 DNS-запись» ──────────────────────────────────────────────────────────

async def test_the_dns_screen_reads_without_writing_and_the_provider_cycles(world):
    svc = world.svc
    agent = _client(svc)
    svc.__dict__.pop("_rsv_own_ip", None)
    svc.rsv_update("rsv_dns", own_last="", own_last_host="")
    d = await _as(ADMIN, agent.reserve.dns)                                 # чтение — в читающей транзакции
    assert d.provider == "manual" and d.own_ip == rm.OWN_IP
    assert not svc.rsv_get("rsv_dns").get("own_last"), "чтение экрана запомнило свой адрес"
    await _as(ADMIN, agent.reserve.dns_provider_next)
    assert svc.reserve_dns_provider() == "cloudflare"
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, lambda: agent.reserve.dns_token_put("два слова"))
    assert e.value.data.get("why") == SAID and "одна строка без пробелов" in e.value.data["detail"]
    await _as(ADMIN, lambda: agent.reserve.dns_token_put("DUMMY-token"))
    assert (await _as(ADMIN, agent.reserve.dns)).has_token is True
    got = await _as(ADMIN, agent.reserve.dns_check)
    assert got.text and isinstance(got.ok, bool)


# ── приглашение и код ────────────────────────────────────────────────────────

async def test_the_invitation_is_shown_once_and_its_line_stays_out_of_every_journal(alone, steps, caplog):
    caplog.set_level(logging.DEBUG)
    agent = _client(alone)
    got = await _as(ADMIN, agent.reserve.invite, key="press-invite")
    st = alone.reserve_invite()
    assert got.token == st["token"] and got.invite.id == st["id"] and not got.stale
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, agent.reserve.invite, key="press-invite")          # повтор нажатия не выпускает второе
    assert e.value.data.get("why") == "shown_once" and alone.reserve_invite()["id"] == st["id"]
    await _as(ADMIN, lambda: agent.reserve.invite_message_put(ADMIN, 77))
    assert alone.reserve_invite()["msg"] == [ADMIN, 77] and steps.calls == [("ensure",), ("wake",)]
    secret = st["peer_priv"]
    for text in (repr(_journal(alone)), caplog.text):
        assert got.token not in text and secret not in text
    assert _rows(alone, "reserve.invite") == [(f"telegram:{ADMIN}", "ok")]


async def _connected(services) -> Acceptor:
    acc = Acceptor(services.reserve_invite()["id"])
    out = services.reserve_pair_hello(acc.hello())
    acc.eph_in(out["body"])
    return acc


@pytest.mark.parametrize("texts, result, step", [
    (["K7F"], "format", None),
    (["AAAAAA"], "wrong", ("wrong", 2)),
    (["AAAAAA", "BBBBBB", "CCCCCC"], "refused", ("close", "code", False)),
    ([None], "ok", ("accepted",)),
])
async def test_the_code_step_of_the_channel_follows_the_result(alone, steps, texts, result, step):
    agent = _client(alone)
    await _as(ADMIN, agent.reserve.invite)
    acc = await _connected(alone)
    got = None
    for text in texts:
        wrong = text if text != acc.code.replace("-", "") else "ZZZZZZ"
        got = await _as(ADMIN, lambda t=(acc.code if text is None else wrong): agent.reserve.pair_code(t))
    assert got is not None and got.result == result
    assert (got.invite is None) is (result == "format")
    assert (steps.calls[-1] if steps.calls else None) == step


async def test_an_expired_invitation_closes_the_pairing_with_its_message(alone, steps):
    agent = _client(alone)
    await _as(ADMIN, agent.reserve.invite)
    await _connected(alone)
    alone.rsv_update("rsv_invite", expires="2020-01-01T00:00:00+03:00")
    got = await _as(ADMIN, lambda: agent.reserve.pair_code("AAAAAA"))
    assert got.result == "expired" and got.invite is not None and steps.calls[-1] == ("close", "expired", True)


async def test_cancel_by_a_previous_button_keeps_the_running_invitation(alone, steps):
    agent = _client(alone)
    await _as(ADMIN, agent.reserve.invite)
    pid = alone.reserve_invite()["id"]
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, lambda: agent.reserve.invite_cancel(pid + "x"))
    assert e.value.data.get("why") == FOREIGN and not steps.calls
    got = await _as(ADMIN, lambda: agent.reserve.invite_cancel(pid))
    assert got.role == "inviter" and got.invite.id == pid and steps.calls == [("close", "cancel", False)]


async def test_cancel_without_an_invitation_is_gone(alone):
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, lambda: _client(alone).reserve.invite_cancel(""))
    assert e.value.data.get("why") == GONE


# ── принятие ─────────────────────────────────────────────────────────────────

async def test_accepting_keeps_the_line_out_of_every_journal(alone, steps, caplog):
    caplog.set_level(logging.DEBUG)
    agent = _client(alone)
    inv = Inviter()
    info = await _as(ADMIN, lambda: agent.reserve.accept_check(inv.token))
    assert (info.host, info.port, info.has_gateway) == (rc.HOST_B, 47101, True)
    got = await _as(ADMIN, lambda: agent.reserve.accept_go(inv.token, False), key="press-go")
    assert got.host == rc.HOST_B and alone.reserve_invite()["role"] == "acceptor"
    assert settings.get_bool("reserve.rf_via_mine", True) is False
    for text in (repr(_journal(alone)), caplog.text):
        assert inv.token not in text and inv.peer_priv not in text
    assert _rows(alone, "reserve.accept_go") == [(f"telegram:{ADMIN}", "ok")]


async def test_a_refused_invitation_is_a_code_with_the_words_of_the_check(alone):
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, lambda: _client(alone).reserve.accept_check(Inviter(expires_in=-60).token))
    assert e.value.data.get("why") == SAID and "Срок приглашения вышел" in e.value.data["detail"]


# ── удаление пары ────────────────────────────────────────────────────────────

async def test_unpair_says_gone_first_and_stops_the_channel_after(world, steps):
    svc = world.svc
    name = await _as(ADMIN, _client(svc).reserve.unpair)
    assert name == "Beta" and not svc.reserve_paired()
    assert steps.calls == [("send", "gone", True), ("shutdown",)]


async def test_unpair_while_users_are_away_is_refused_without_gone(world, steps):
    svc = world.svc
    agent = _client(svc)
    svc.reserve_set_out("away")
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, agent.reserve.unpair)
    assert e.value.data.get("why") == SAID and "сначала верни" in e.value.data["detail"]
    assert svc.reserve_paired() and not steps.calls


# ── права ────────────────────────────────────────────────────────────────────

ACTS = {"ready_put": (True,), "rf_mine_put": (True,), "return_put": (True,), "code_show": (), "code_shown": (),
        "code_renew": (), "code_mail": (), "dns_provider_next": (), "dns_token_put": ("DUMMY",), "dns_check": (),
        "invite": (), "invite_message_put": (1, 2), "pair_code": ("AAAAAA",), "invite_cancel": ("",),
        "accept_check": ("DUMMY",), "accept_go": ("DUMMY", True), "unpair": (), "dns": (), "toggles": ()}


@pytest.mark.parametrize("op", sorted(ACTS))
async def test_a_user_and_the_peer_admin_are_refused_every_section_act(world, make_active_client, op):
    make_active_client(name="Пользователь", tg_id=USER)
    agent = _client(world.svc)
    for uid in (USER, PEER_ADMIN):
        with pytest.raises(ApiError) as e:
            await _as(uid, lambda: getattr(agent.reserve, op)(*ACTS[op]))
        assert (e.value.name, e.value.data.get("why")) == ("denied", "role"), (uid, e.value)
