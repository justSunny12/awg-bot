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
from awgbot.bot.handlers import admincode
from awgbot.bot.middleware import AccessMiddleware
from awgbot.common import config
from awgbot.domain import adminid
from awgbot.domain.notices import adminaccess as texts
from awgbot.proto import events as ev
from tests import eventkit

pytestmark = pytest.mark.integration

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
    admincode._wrong.clear()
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
    mw = AccessMiddleware(services.db, admins=services.admin_accounts, admin_code=services.admin_code_shaped)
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
    await admincode.admin_code(chat, services)
    assert chat.deleted == 1 and chat.answers == [texts.claimed("added")]
    assert [int(n.tg_id) for n in sent] == [FIRST]


async def test_wrong_codes_beyond_the_limit_get_silence(world):
    services, _env = world
    _admin(services, FIRST)
    bad = "A" + "y" * (len(_code(services, "add")) - 1)
    chats = [_Chat(THIRD, bad) for _ in range(admincode.WRONG_MAX + 2)]
    for c in chats:
        await admincode.admin_code(c, services)
    assert [len(c.answers) for c in chats] == [1] * admincode.WRONG_MAX + [0, 0], "перебор кодов без ограничения"
    assert all(c.deleted == 1 for c in chats)
    assert services.admin_accounts() == {FIRST}
