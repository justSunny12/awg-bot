"""Отказ словами человеку (awgbot/bot/errors.py) и реестр слов отказов агента (awgbot/bot/texts/refusals/).

- прежние отказы проекта (ServiceError и родня, отказы AWG, маршрутизации, почты, переезда) — те же
  слова, что прежде: текст, строка сообщения, всплывашка — таблица образцов; прочее, в том числе
  `ApiError`, который прежний слой получил, позвав модуль агента напрямую, — «внутренняя ошибка»;
- отказ агента, прошедший через клиента (вызов и элемент пачки), помнит свою операцию;
- общие коды: служба хоста не ответила агенту (`unavailable{via: core}`) — свои слова; чужое по
  владению, роли, поставщику (`denied{owner,role,via}`) — те же слова «кнопка устарела», что бот
  говорил, проверяя сам; прочие коды без слов области — «внутренняя ошибка», как прежде;
- слова области — главнее общего кода; функция слов получает данные отказа; размеченные слова — как
  есть в строке сообщения и без тегов во всплывашке, прочие — экранированы;
- строка итога не ставит второй значок перед словами, которые начинаются значком;
- реестр: операция каждого ключа — настоящая операция договора агента; одна пара «операция,
  причина» у двух областей — ошибка сборки реестра;
- агент не ответил: слова заглушки; администратору — подсказка и «🔄 Повторить» экрана, на котором
  агент замолчал (не из реестра — главной), прочим — без кнопок;
- реестр экранов: агент не ответил — отказ уходит наверх и помнит экран; прочий сбой — «экрана нет»,
  как прежде.

Цена ошибки: отказ агента, сказанный «внутренней ошибкой» там, где бот прежде говорил «кнопка
устарела», — человек думает, что бот сломан; слова не той операции — неверная причина на экране;
отказ прежнего слоя, вдруг заговоривший словами агента, — смена поведения без решения; молчание
агента, проглоченное реестром экранов, — человек не получает ответа вовсе.
"""
from __future__ import annotations

import html
from types import SimpleNamespace

import pytest

from awgbot.bot import errors, screens
from awgbot.bot.agent import AgentDown, modules_of, op_of, scope
from awgbot.bot.agent.refusal import tag
from awgbot.bot.callbacks import RetryCB
from awgbot.bot.keyboards.common import BTN_RETRY
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import common
from awgbot.domain.migration.common import ServiceErrorMigration
from awgbot.domain.services import ServiceError
from awgbot.domain.services.types import ServiceErrorHtml
from awgbot.infra.awg import AwgError
from awgbot.infra.mail import MailError
from awgbot.infra.routing import RoutingError
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import ops_of
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests.botagent import ROLE_CAPS
from tests.fakeagent import FakeAgent

pytestmark = pytest.mark.unit

ACTOR = "telegram:4242"
SAMPLE = "образец <a&b>"
SAMPLE_HTML = "образец &lt;a&amp;b&gt;"


def _via_client(name: str, data: dict | None = None, op: str = "devices.rename") -> RemoteError:
    """Отказ агента, каким его отдаёт клиент: с провода и с пометкой операции."""
    return tag(RemoteError(name, data or {}, via="agent"), op)


# ── прежние отказы: те же слова ─────────────────────────────────────────────

# (исключение, текст, строка сообщения, всплывашка, говорит ли словами)
PRIOR = [
    (ServiceError(SAMPLE), SAMPLE, f"⚠️ {SAMPLE_HTML}", toast_cap(SAMPLE), True),
    (ServiceErrorHtml("ключ <code>a&amp;b</code>"), "ключ a&b", "⚠️ ключ <code>a&amp;b</code>", "Ключ a&b", True),
    (AwgError("  образец  "), "образец", "⚠️ образец", "Образец", True),
    (RoutingError(SAMPLE), SAMPLE, f"⚠️ {SAMPLE_HTML}", toast_cap(SAMPLE), True),
    (MailError(SAMPLE), SAMPLE, f"⚠️ {SAMPLE_HTML}", toast_cap(SAMPLE), True),
    (ServiceErrorMigration(SAMPLE), SAMPLE, f"⚠️ {SAMPLE_HTML}", toast_cap(SAMPLE), True),
    (ServiceError(""), errors.INTERNAL, f"⚠️ {errors.INTERNAL}", errors.INTERNAL, True),
    (KeyError("tg_id"), errors.INTERNAL, f"⚠️ {errors.INTERNAL}", errors.INTERNAL, False),
    (RuntimeError("database is locked"), errors.INTERNAL, f"⚠️ {errors.INTERNAL}", errors.INTERNAL, False),
    # отказ агента без пометки клиента — прежний слой позвал модуль напрямую: говорит как прежде
    (ApiError("unavailable", {"via": "core"}), errors.INTERNAL, f"⚠️ {errors.INTERNAL}", errors.INTERNAL, False),
    (RemoteError("denied", {"why": "owner"}, via="agent"), errors.INTERNAL, f"⚠️ {errors.INTERNAL}",
     errors.INTERNAL, False),
]


@pytest.mark.parametrize("e, text, line, toast, said", PRIOR, ids=lambda v: type(v).__name__ if isinstance(v, BaseException) else None)
def test_prior_refusals_keep_their_words(e, text, line, toast, said):
    assert errors.error_text(e) == text
    assert errors.error_line(e) == line
    assert errors.error_toast(e) == toast
    assert errors.spoken(e) is said


def test_a_prior_line_keeps_its_prefix_even_before_a_marked_text():
    assert errors.error_line(MailError("⚠️ образец"), "🔴") == "🔴 ⚠️ образец"
    assert errors.error_line(ServiceError(SAMPLE), "🔴") == f"🔴 {SAMPLE_HTML}"


# ── отказ агента через клиента ──────────────────────────────────────────────

async def test_a_refusal_through_the_client_remembers_its_operation():
    fake = FakeAgent("client")
    fake.refuse("devices.rename", "denied", {"why": "owner"})
    client = fake.client()
    with scope(ACTOR, "1:2:x"), pytest.raises(ApiError) as got:
        await client.devices.rename(1, "Телефон")
    assert op_of(got.value) == "devices.rename"
    assert errors.error_toast(got.value) == toast_cap(Toast.stale)


async def test_a_refused_read_in_a_batch_remembers_its_own_operation():
    fake = FakeAgent("client")
    fake.refuse("devices.count", "unavailable", {"via": "core", "code": "busy"})
    client = fake.client()
    with scope(ACTOR, None):
        with pytest.raises(ApiError) as got:
            await client.batch(client.devices.get.call(1), client.devices.count.call(2))
        assert op_of(got.value) == "devices.count"
        assert errors.error_text(got.value) == common.CORE_DOWN
        _dev, kept = await client.batch(client.devices.get.call(1), client.devices.count.call(2), partial=True)
    assert isinstance(kept, ApiError) and op_of(kept) == "devices.count"


async def test_a_silent_agent_speaks_with_the_stub_words():
    fake = FakeAgent("client")
    client = fake.client()
    fake.silence()
    with scope(ACTOR, None), pytest.raises(AgentDown) as got:
        await client.devices.get(1)
    assert errors.error_text(got.value) == common.AGENT_DOWN_USER
    assert errors.spoken(got.value)
    assert op_of(got.value) == ""


def test_the_tag_is_set_once():
    e = _via_client("failed", {"why": "x"}, "devices.add")
    assert op_of(tag(e, "devices.remove")) == "devices.add"


# ── общие коды ──────────────────────────────────────────────────────────────

def test_the_host_service_not_answering_the_agent_has_its_words():
    e = _via_client("unavailable", {"via": "core", "code": "busy", "why": "ours"})
    assert errors.error_text(e) == common.CORE_DOWN
    assert errors.error_toast(e) == toast_cap(common.CORE_DOWN)
    assert errors.error_html(e) == html.escape(common.CORE_DOWN, quote=False)
    assert errors.spoken(e)


def test_a_line_does_not_mark_the_marked_words_twice():
    e = _via_client("unavailable", {"via": "core"})
    assert common.CORE_DOWN.startswith("⚠️")
    assert errors.error_line(e) == common.CORE_DOWN
    assert errors.error_line(e, "🔴") == common.CORE_DOWN


@pytest.mark.parametrize("why", ["owner", "role", "via"])
def test_a_denial_the_bot_used_to_check_itself_says_the_button_is_stale(why):
    e = _via_client("denied", {"why": why})
    assert errors.error_text(e) == Toast.stale
    assert errors.error_line(e) == f"⚠️ {Toast.stale}"
    assert errors.spoken(e)


@pytest.mark.parametrize("name, data", [
    ("denied", {"why": "actor"}), ("denied", {"why": "no_rule"}), ("busy", {"retry": True}),
    ("timeout", {"op": "devices.rename"}), ("failed", {"why": "no_device"}), ("invalid", {"path": "$.name"}),
    ("unavailable", {"via": "resolver"}), ("internal", {}), ("stale", {}), ("conflict", {"why": "idem"}),
])
def test_codes_without_words_stay_an_internal_error(name, data):
    e = _via_client(name, data)
    assert errors.error_text(e) == errors.INTERNAL
    assert errors.error_line(e) == f"⚠️ {errors.INTERNAL}"
    assert not errors.spoken(e)


# ── слова области ───────────────────────────────────────────────────────────

@pytest.fixture()
def area(monkeypatch):
    words = {
        ("devices.rename", "owner"): "своё <слово>",
        ("devices.rename", "taken"): lambda data: f"занято: {data['name']}",
        ("devices.rename", "marked"): "<b>жирно</b> &amp; дальше",
    }
    monkeypatch.setattr(refusals, "WORDS", words)
    monkeypatch.setattr(refusals, "MARKUP", frozenset({("devices.rename", "marked")}))
    return words


def test_area_words_win_over_the_general_code(area):
    e = _via_client("denied", {"why": "owner"})
    assert errors.error_text(e) == "своё <слово>"
    assert errors.error_line(e) == "⚠️ своё &lt;слово&gt;"
    other = _via_client("denied", {"why": "owner"}, "devices.remove")
    assert errors.error_text(other) == Toast.stale


def test_an_area_word_function_gets_the_refusal_data(area):
    e = _via_client("failed", {"why": "taken", "name": "<x>"})
    assert errors.error_text(e) == "занято: <x>"
    assert errors.error_html(e) == "занято: &lt;x&gt;"


def test_marked_area_words_stay_marked_in_a_line_and_lose_tags_in_a_toast(area):
    e = _via_client("failed", {"why": "marked"})
    assert errors.error_line(e) == "⚠️ <b>жирно</b> &amp; дальше"
    assert errors.error_toast(e) == "Жирно & дальше"


async def test_area_words_reach_a_refusal_through_the_client(area):
    fake = FakeAgent("client")
    fake.refuse("devices.rename", "failed", {"why": "taken", "name": "A"})
    client = fake.client()
    with scope(ACTOR, "1:2:x"), pytest.raises(ApiError) as got:
        await client.devices.rename(1, "Телефон")
    assert errors.error_text(got.value) == "занято: A"


# ── реестр ──────────────────────────────────────────────────────────────────

def _all_ops() -> set[str]:
    ops: set[str] = set()
    for caps in ROLE_CAPS.values():
        for module, api in modules_of(caps).values():
            ops |= {f"{module}.{name}" for name in ops_of(api, module)}
    return ops


def test_every_registry_key_names_a_real_operation_and_a_reason():
    known = _all_ops()
    assert "devices.rename" in known
    for (op, why), entry in refusals.WORDS.items():
        assert op in known, f"слова отказа операции, которой нет в договорах: {op}"
        assert isinstance(why, str) and why, (op, why)
        assert isinstance(entry, str) or callable(entry), (op, why)
    assert refusals.MARKUP <= set(refusals.WORDS)


def test_one_operation_and_reason_in_two_areas_breaks_the_registry(monkeypatch):
    key = ("devices.rename", "taken")
    monkeypatch.setattr(refusals, "_AREAS", (SimpleNamespace(WORDS={key: "a"}),
                                             SimpleNamespace(WORDS={key: "b"}, MARKUP=frozenset({key}))))
    with pytest.raises(ValueError):
        refusals._merged()
    monkeypatch.setattr(refusals, "_AREAS", (SimpleNamespace(WORDS={key: "a"}),
                                             SimpleNamespace(WORDS={("devices.add", "x"): "b"}, MARKUP=frozenset({("devices.add", "x")}))))
    words, markup = refusals._merged()
    assert set(words) == {key, ("devices.add", "x")} and markup == {("devices.add", "x")}


# ── агент не ответил: заглушка ──────────────────────────────────────────────

def _silent() -> AgentDown:
    return AgentDown(RemoteError("unavailable", {"why": "connect"}, via="agent"))


@pytest.mark.parametrize("role", ["", "client", "invited", "activation", "peer_admin"])
def test_the_stub_for_anyone_but_the_administrator_is_one_line_without_buttons(role):
    assert errors.down_parts(_silent(), role) == (common.AGENT_DOWN_USER, None)


def test_the_administrator_stub_retries_the_screen_where_the_agent_went_silent():
    text, markup = errors.down_parts(_silent(), "admin")
    assert text == common.AGENT_DOWN_ADMIN
    [[button]] = markup.inline_keyboard
    assert button.text == BTN_RETRY and button.callback_data == RetryCB(kind="main", ref=0).pack()
    e = _silent()
    e.screen = ("cl", 7)
    [[button]] = errors.down_parts(e, "admin")[1].inline_keyboard
    assert button.callback_data == RetryCB(kind="cl", ref=7).pack()


# ── реестр экранов ──────────────────────────────────────────────────────────

async def test_the_screen_registry_lets_a_silent_agent_through_and_remembers_the_screen(monkeypatch):
    async def down(*args, **kwargs):
        raise _silent()
    monkeypatch.setattr(screens, "_render", down)
    with pytest.raises(AgentDown) as got:
        await screens.render("cl", "7", services=None, role="admin")
    assert got.value.screen == ("cl", 7)


async def test_the_innermost_screen_is_kept(monkeypatch):
    inner = _silent()
    inner.screen = ("dev", 3)

    async def down(*args, **kwargs):
        raise inner
    monkeypatch.setattr(screens, "_render", down)
    with pytest.raises(AgentDown) as got:
        await screens.render("devices", 0, services=None, role="admin")
    assert got.value.screen == ("dev", 3)


async def test_any_other_screen_failure_is_still_no_screen(monkeypatch):
    async def broken(*args, **kwargs):
        raise _via_client("unavailable", {"via": "core"})
    monkeypatch.setattr(screens, "_render", broken)
    assert await screens.render("cl", 7, services=None, role="admin") is None
