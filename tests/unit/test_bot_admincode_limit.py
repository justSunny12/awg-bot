"""Код администратора у бота: отказы агента — молчание за пределом неверных кодов, прежние слова на прочее.

Счёт неверных кодов ведёт агент; бот своего не держит. Агент здесь подставной: отказ задаёт тест.

Цена ошибки: на отказ «слишком много неверных кодов» бот отвечает — перебирающий видит, что его
считают, и слышит ответ на каждое слово; бот считает сам — перезапуск обнуляет счёт; отказ по
правам, проглоченный как «слишком много», — молчание вместо ошибки там, где её ждут.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from aiogram.types import User

from awgbot.agent.identity.model import CODE_BODY, TOO_MANY
from awgbot.bot.agent import scope
from awgbot.bot.handlers import admincode
from awgbot.proto.errors import ApiError
from tests.fakeagent import FakeAgent

pytestmark = pytest.mark.unit

UID = 7103
CODE = "A" + "y" * CODE_BODY


class _Chat:
    def __init__(self, uid: int = UID, text: str = CODE) -> None:
        self.from_user = User.model_construct(id=uid, is_bot=False, first_name="Анна", username="anna")
        self.text, self.bot = text, None
        self.deleted, self.answers = 0, []

    async def delete(self):
        self.deleted += 1

    async def answer(self, text, **_):
        self.answers.append(text)


class _Words:
    """Слова прежнего слоя: что его спросили и что он ответил."""

    def __init__(self) -> None:
        self.refused: list[tuple[int, str]] = []
        self.accepted: list[int] = []

    def admin_accounts(self) -> set[int]:
        return {7101}

    def admin_code_refused(self, uid: int, e: ApiError) -> dict:
        why = str(e.data.get("why") or "")
        self.refused.append((uid, why))
        return {"ok": False, "why": why, "text": f"DUMMY {why}", "notes": []}

    def admin_code_accepted(self, uid: int, before, got, **_) -> dict:
        self.accepted.append(uid)
        return {"ok": True, "why": "", "text": "DUMMY ok", "notes": [SimpleNamespace(tg_id=7101)]}


@pytest.fixture
def sent(monkeypatch):
    out: list = []

    async def send(bot, notes):
        out.extend(notes)
    monkeypatch.setattr(admincode, "send_notifications", send)
    return out


async def _claim(fake: FakeAgent, words: _Words, chat: _Chat, *, stranger: bool = False) -> None:
    agent = getattr(fake, "bot_client", None)                 # привет — один на подставного агента
    if agent is None:
        agent = fake.bot_client = fake.client()
    with scope(f"telegram:{chat.from_user.id}", None):
        await admincode.claim(chat, words, agent, chat.text, stranger=stranger)


@pytest.mark.parametrize("stranger", [False, True])
async def test_too_many_wrong_codes_get_silence_and_the_message_is_removed(sent, stranger):
    fake, words, chat = FakeAgent("client"), _Words(), _Chat()
    fake.refuse("identity.claim", "denied", {"why": TOO_MANY})
    await _claim(fake, words, chat, stranger=stranger)
    assert chat.deleted == 1 and chat.answers == [] and sent == []
    assert words.refused == [] and words.accepted == [], "за пределом бот спросил слова отказа"


async def test_the_bot_keeps_no_count_of_its_own(sent):
    """Сколько бы неверных кодов ни пришло, спрашивает бот агента каждый раз — и отвечает его отказом."""
    fake, words = FakeAgent("client"), _Words()
    fake.refuse("identity.claim", "failed", {"why": "code_unknown"})
    chats = [_Chat() for _ in range(12)]
    for chat in chats:
        await _claim(fake, words, chat)
    assert [c.answers for c in chats] == [["DUMMY code_unknown"]] * 12
    assert len([c for c in fake.calls if c.op == "identity.claim"]) == 12
    assert not hasattr(admincode, "_wrong") and not hasattr(admincode, "WRONG_MAX")


async def test_after_the_agent_lets_go_the_bot_answers_again(sent):
    fake, words = FakeAgent("client"), _Words()
    fake.refuse("identity.claim", "denied", {"why": TOO_MANY})
    quiet = _Chat()
    await _claim(fake, words, quiet)
    fake.refuse("identity.claim", "failed", {"why": "code_unknown"})
    loud = _Chat()
    await _claim(fake, words, loud)
    assert quiet.answers == [] and loud.answers == ["DUMMY code_unknown"]


async def test_another_denial_is_not_taken_for_the_limit(sent):
    fake, words, chat = FakeAgent("client"), _Words(), _Chat()
    fake.refuse("identity.claim", "denied", {"why": "not_telegram"})
    with pytest.raises(ApiError) as e:
        await _claim(fake, words, chat)
    assert e.value.name == "denied" and chat.deleted == 1 and chat.answers == []


async def test_a_refused_code_is_answered_in_the_words_of_the_refusal(sent):
    fake, words, chat = FakeAgent("client"), _Words(), _Chat()
    fake.refuse("identity.claim", "failed", {"why": "code_expired"})
    await _claim(fake, words, chat)
    assert chat.deleted == 1 and chat.answers == ["DUMMY code_expired"] and words.refused == [(UID, "code_expired")]


async def test_a_stranger_with_an_unknown_code_gets_no_answer_and_with_another_refusal_does(sent):
    fake, words = FakeAgent("client"), _Words()
    fake.refuse("identity.claim", "failed", {"why": "code_unknown"})
    unknown = _Chat()
    await _claim(fake, words, unknown, stranger=True)
    fake.refuse("identity.claim", "failed", {"why": "code_expired"})
    expired = _Chat()
    await _claim(fake, words, expired, stranger=True)
    assert unknown.answers == [] and expired.answers == ["DUMMY code_expired"]


async def test_an_accepted_code_tells_the_others_and_answers(sent):
    fake, words, chat = FakeAgent("client"), _Words(), _Chat()
    await _claim(fake, words, chat)
    assert chat.answers == ["DUMMY ok"] and [n.tg_id for n in sent] == [7101] and words.accepted == [UID]
