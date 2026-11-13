"""Код администратора сообщением и второй аккаунт администратора в боте
(awgbot/domain/services/adminaccess.py, awgbot/bot/handlers/admincode.py,
awgbot/bot/middleware.py).

- код «первый» от незнакомого аккаунта делает его администратором; «добавить» — добавляет
  аккаунт, прежнему уходит уведомление; «заменить» — оставляет единственным, отвязанным
  уходит уведомление, файл окружения сводится к новой основной привязке;
- отказы: неизвестный и просроченный код, аккаунт уже у другого профиля, предел привязок —
  ничего не меняется, ответ называет причину;
- middleware: второй аккаунт администратора получает роль `admin`; отвязанный — больше
  не администратор без перезапуска; незнакомец с текстом по форме кода проходит до
  обработчика, с прочим текстом — молчание;
- обработчик: сообщение с кодом удаляется, неверные коды после предела — молчание.

Цена ошибки: код администратора, принятый не от того или дважды; отвязанный аккаунт,
оставшийся администратором до перезапуска; смена доступа, о которой прежний администратор
не узнал; перебор кодов без ограничения.
"""
from __future__ import annotations

import pytest
from aiogram.types import Message, User

from awgbot.agent import access_cache
from awgbot.agent.identity.model import ADMIN_MISS_MAX
from awgbot.bot.handlers import admincode
from tests.botagent import Thin, access_of
from awgbot.common import config
from awgbot.domain import adminid
from awgbot.domain.notices import adminaccess as texts
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc

pytestmark = pytest.mark.integration
rsv = rc.rsv

FIRST, SECOND, THIRD, USER = 7101, 7102, 7103, 7150


@pytest.fixture()
def world(services, monkeypatch, tmp_path):
    monkeypatch.delitem(vars(config), "ADMIN_ID", raising=False)
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", 0)             # установка без администратора
    monkeypatch.setattr(config, "_admin_source", None)
    env = tmp_path / "env"
    env.write_text("BOT_TOKEN=DUMMY\n", encoding="utf-8")
    monkeypatch.setattr(config, "ENV_PATH", env)
    access_cache.invalidate_all()
    _ = services.agent
    config.admin_source_set(adminid.source(services))
    yield services, env
    adminid.stop()
    monkeypatch.setenv("ADMIN_ID", "1")


def _code(services, mode: str) -> str:
    return services.agent.identity.admin_code(mode).code


def _admin(services, tg: int) -> None:
    got = services.admin_code_claim(tg, _code(services, "first"))
    assert got["ok"] and got["variant"] == "first", got


# ── предъявление ────────────────────────────────────────────────────────────

def test_the_first_code_makes_the_account_the_admin_and_the_environment_follows(world):
    services, env = world
    got = services.admin_code_claim(FIRST, _code(services, "first"), name="Анна", handle="anna")
    assert got["ok"] and got["variant"] == "first" and got["notes"] == [] and got["text"] == texts.claimed("first")
    assert services.admin_accounts() == {FIRST} and config.ADMIN_ID == FIRST
    assert f"ADMIN_ID={FIRST}" in env.read_text() and config.admin_env() == FIRST


def test_an_added_account_is_an_admin_too_and_the_first_one_is_told(world):
    services, env = world
    _admin(services, FIRST)
    got = services.admin_code_claim(SECOND, _code(services, "add"), name="Борис")
    assert got["ok"] and got["variant"] == "added"
    assert services.admin_accounts() == {FIRST, SECOND} and config.ADMIN_ID == FIRST, "основной аккаунт сменился"
    assert [int(n.tg_id) for n in got["notes"]] == [FIRST] and got["notes"][0].force_sound
    assert eventkit.names(got["notes"]) == [ev.name(ev.evt_service_admin_access_changed, "added")]
    assert got["notes"][0].text == texts.changed("added", texts.account(SECOND, "Борис"))
    assert f"ADMIN_ID={FIRST}" in env.read_text()


def test_a_replacing_code_leaves_one_account_and_tells_the_dropped_ones(world):
    services, env = world
    _admin(services, FIRST)
    assert services.admin_code_claim(SECOND, _code(services, "add"))["ok"]
    got = services.admin_code_claim(THIRD, _code(services, "replace"))
    assert got["ok"] and got["variant"] == "replaced"
    assert services.admin_accounts() == {THIRD} and config.ADMIN_ID == THIRD
    assert sorted(int(n.tg_id) for n in got["notes"]) == [FIRST, SECOND]
    assert set(eventkit.names(got["notes"])) == {ev.name(ev.evt_service_admin_access_changed, "dropped")}
    assert f"ADMIN_ID={THIRD}" in env.read_text() and config.admin_env() == THIRD, "окружение не сведено с новым администратором"


@pytest.mark.parametrize("why", ["unknown", "used"])
def test_a_code_that_is_not_live_changes_nothing(world, why):
    services, _env = world
    _admin(services, FIRST)
    code = _code(services, "add")
    if why == "used":
        assert services.admin_code_claim(SECOND, code)["ok"]
    else:
        code = "A" + ("x" * (len(code) - 1))
    before = services.admin_accounts()
    got = services.admin_code_claim(THIRD, code)
    assert not got["ok"] and got["notes"] == [] and services.admin_accounts() == before
    assert got["text"] == texts.refused(got["why"])


def test_an_account_of_another_profile_is_refused_with_its_name(world, make_active_client):
    from awgbot.agent.identity.model import BOUND_ELSEWHERE, TELEGRAM_MAX
    services, _env = world
    _admin(services, FIRST)
    make_active_client(tg_id=USER)
    got = services.admin_code_claim(USER, _code(services, "add"))
    assert not got["ok"] and got["why"] == BOUND_ELSEWHERE and services.admin_accounts() == {FIRST}
    name = services.db.get_client_by_tg(USER).name
    assert got["text"] == texts.refused(BOUND_ELSEWHERE, name, TELEGRAM_MAX) != texts.refused(BOUND_ELSEWHERE)


# ── middleware ──────────────────────────────────────────────────────────────

def _msg(text: str):
    return Message.model_construct(message_id=1, date=0, chat=None, text=text)


async def _role(services, uid: int, text: str = "привет"):
    mw = access_of(services)
    seen: dict = {}

    async def handler(event, data):
        seen.update(data)
        return "HANDLED"
    user = User.model_construct(id=uid, is_bot=False, first_name="U", username="")
    got = await mw(handler, _msg(text), {"event_from_user": user})
    return seen.get("role") if got == "HANDLED" else None


async def test_the_second_account_of_the_admin_gets_the_admin_role(world):
    services, _env = world
    _admin(services, FIRST)
    assert await _role(services, SECOND) is None, "незнакомец до кода получил роль"
    assert services.admin_code_claim(SECOND, _code(services, "add"))["ok"]
    assert await _role(services, SECOND) == "admin" and await _role(services, FIRST) == "admin"


async def test_a_dropped_account_is_no_admin_at_once(world):
    services, _env = world
    _admin(services, FIRST)
    assert await _role(services, FIRST) == "admin"
    assert services.admin_code_claim(SECOND, _code(services, "replace"))["ok"]
    assert await _role(services, FIRST) is None, "отвязанный аккаунт остался администратором"
    assert await _role(services, SECOND) == "admin"


async def test_a_stranger_passes_only_with_a_text_shaped_as_an_admin_code(world):
    services, _env = world
    code = _code(services, "first")
    assert await _role(services, THIRD, code) == "activation"
    assert await _role(services, THIRD, "A" * 5) is None and await _role(services, THIRD, code.lower()) is None


# ── обработчик ──────────────────────────────────────────────────────────────

class _Chat:
    def __init__(self, uid: int, text: str) -> None:
        self.from_user = User.model_construct(id=uid, is_bot=False, first_name="Анна", username="anna")
        self.text, self.bot = text, None
        self.deleted, self.answers = 0, []

    async def delete(self):
        self.deleted += 1

    async def answer(self, text, **_):
        self.answers.append(text)


async def test_the_handler_removes_the_code_message_and_answers(world, monkeypatch):
    services, _env = world
    sent: list = []

    async def send(bot, notes):
        sent.extend(notes)
    monkeypatch.setattr(admincode, "send_notifications", send)
    _admin(services, FIRST)
    chat = _Chat(SECOND, _code(services, "add"))
    await Thin(services, chat.from_user.id)(admincode.admin_code, chat, services)
    assert chat.deleted == 1 and chat.answers == [texts.claimed("added")]
    assert [int(n.tg_id) for n in sent] == [FIRST]


async def test_wrong_codes_beyond_the_limit_get_silence(world):
    services, _env = world
    _admin(services, FIRST)
    bad = "A" + "y" * (len(_code(services, "add")) - 1)
    chats = [_Chat(THIRD, bad) for _ in range(ADMIN_MISS_MAX + 2)]
    for c in chats:
        await Thin(services, c.from_user.id)(admincode.admin_code, c, services)
    assert [len(c.answers) for c in chats] == [1] * ADMIN_MISS_MAX + [0, 0], "перебор кодов без ограничения"
    assert all(c.deleted == 1 for c in chats)
    assert services.admin_accounts() == {FIRST}


# ── края по ревью ───────────────────────────────────────────────────────────

def test_a_code_from_an_account_that_is_the_admin_already_changes_nothing_and_alarms_nobody(world):
    """«Добавить» от своего же аккаунта и «заменить» от единственного: привязки те же — ни тревоги
    остальным аккаунтам, ни слов «добавлен ещё один аккаунт»."""
    services, _env = world
    _admin(services, FIRST)
    assert services.admin_code_claim(SECOND, _code(services, "add"))["ok"]
    for tg, mode in ((FIRST, "add"), (SECOND, "add")):
        got = services.admin_code_claim(tg, _code(services, mode))
        assert got["ok"] and got["variant"] == "same" and got["notes"] == [] and got["text"] == texts.ALREADY, got
    assert services.admin_accounts() == {FIRST, SECOND}


def test_the_dropped_accounts_are_not_told_who_the_new_admin_is(world):
    services, _env = world
    _admin(services, FIRST)
    got = services.admin_code_claim(SECOND, _code(services, "replace"), name="Новый", handle="newacc")
    (note,) = got["notes"]
    assert int(note.tg_id) == FIRST and "newacc" not in note.text and "Новый" not in note.text, \
        "отвязанному аккаунту назван новый аккаунт администратора"
    assert note.text == texts.changed("replaced", "", dropped=True)


async def test_a_stranger_with_a_word_shaped_as_a_code_gets_no_answer(world):
    services, _env = world
    _admin(services, FIRST)
    chat = _Chat(THIRD, "Aleksandrova")
    await Thin(services, chat.from_user.id)(admincode.admin_code, chat, services, role="activation")
    assert chat.answers == [] and chat.deleted == 1, "незнакомцу бот ответил на слово по форме кода"
    known = _Chat(FIRST, "Aleksandrova")
    await Thin(services, known.from_user.id)(admincode.admin_code, known, services, role="admin")
    assert known.answers == [texts.refused("code_unknown")]


async def test_an_admin_code_sent_by_the_code_command_goes_the_same_way(world, monkeypatch):
    from awgbot.bot.handlers.client import main as client_main
    services, _env = world
    chat = _Chat(FIRST, "")
    await Thin(services, FIRST, role="activation")(client_main._try_activate, chat, services, _code(services, "first"))
    assert chat.answers == [texts.claimed("first")] and chat.deleted == 1
    assert services.admin_accounts() == {FIRST}


async def test_the_other_accounts_are_told_even_when_the_answer_does_not_go(world, monkeypatch):
    services, _env = world
    sent: list = []

    async def send(bot, notes):
        sent.extend(notes)
    monkeypatch.setattr(admincode, "send_notifications", send)
    _admin(services, FIRST)
    chat = _Chat(SECOND, _code(services, "add"))

    async def broken(text, **_):
        raise RuntimeError("DUMMY: telegram down")
    chat.answer = broken
    await Thin(services, chat.from_user.id)(admincode.admin_code, chat, services)
    assert [int(n.tg_id) for n in sent] == [FIRST], "смена записана, а остальным аккаунтам не сказано"


async def test_the_second_account_is_an_admin_for_the_guest_instance_and_the_gateway_too(world):
    from tests.botagent import dispatcher_of
    services, _env = world
    _admin(services, FIRST)
    assert services.admin_code_claim(SECOND, _code(services, "add"))["ok"]
    for role, want in (("client", True), ("guest", True), ("gateway", True)):
        dp = dispatcher_of(role, services)
        mw = dp.message.outer_middleware.middlewares[-1] if hasattr(dp.message.outer_middleware, "middlewares") \
            else list(dp.message.outer_middleware)[-1]
        seen: dict = {}

        async def handler(event, data, _seen=seen):
            _seen.update(data)
            return "HANDLED"
        access_cache.invalidate_all()
        user = User.model_construct(id=SECOND, is_bot=False, first_name="U", username="")
        await mw(handler, _msg("привет"), {"event_from_user": user})
        assert (seen.get("role") == "admin") is want, f"{role}: второй аккаунт администратора"
        assert mw._admin_code is (role == "client"), f"{role}: приём кода администратора"


# ── пара серверов ───────────────────────────────────────────────────────────

def test_the_peer_admin_is_the_account_the_pair_named_not_the_first_binding(world, rsv):
    """Аккаунт администратора второго сервера — второй аккаунт администратора этого: роль достаётся
    участнику с двумя привязками, а администратором второго сервера остаётся названный парой аккаунт."""
    services, _env = world
    _admin(services, FIRST)
    assert services.admin_code_claim(SECOND, _code(services, "add"))["ok"]
    rc.pair_as_inviter(services, rsv)
    services.db.reserve_peer_admin_set(SECOND)
    services.rsv_update("rsv_peer_admin", admin_id=SECOND)
    assert services.db.reserve_peer_admin_id() == SECOND, "администратором второго сервера назван основной аккаунт"
    assert services.reserve_self_peer_admin() is False or services.reserve_code_sender_ok(SECOND)


def test_the_emergency_code_is_taken_from_any_account_of_the_shared_admin(world, rsv):
    services, _env = world
    _admin(services, FIRST)
    assert services.admin_code_claim(SECOND, _code(services, "add"))["ok"]
    rc.pair_as_inviter(services, rsv)
    services.db.reserve_peer_admin_set(FIRST)                    # один человек ведёт оба сервера
    services.rsv_update("rsv_peer_admin", admin_id=FIRST)
    assert services.reserve_self_peer_admin()
    assert services.reserve_code_sender_ok(FIRST) and services.reserve_code_sender_ok(SECOND), \
        "аварийный код со второго аккаунта общего администратора не принимается"
    assert not services.reserve_code_sender_ok(THIRD)

