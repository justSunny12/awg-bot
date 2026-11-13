"""Адреса ссылок-меток события в Telegram (`awgbot/bot/events/href.py`).

Цена ошибки: шаблон поставил метку, а интерфейс её вида не знает — в уведомлении вместо
ссылки на карточку шлюза или профиля остаётся голый текст, и это не ловит ни один эталон
(эталоны хранят метки, не адреса).
"""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from awgbot.bot.events import href as hr
from awgbot.render import words

pytestmark = pytest.mark.unit

RENDER = Path(__file__).resolve().parents[2] / "awgbot" / "render"
KNOWN = set(hr.START) | {"snap", "gateway_bot", "server_bot", "profile_tg", "participant_tg"}
REF_CALLS = {"ref", "link", "account_link", "chat_ref"}


def _services(**kw):
    who = SimpleNamespace(bindings=[SimpleNamespace(provider="cli", subject="root", handle=""),
                                    SimpleNamespace(provider="telegram", subject="7001", handle=kw.get("handle", ""))])
    clients = {5: SimpleNamespace(tg_id=7101, tg_username=kw.get("username", "")), 6: SimpleNamespace(tg_id=None)}
    return SimpleNamespace(
        bot_username=kw.get("bot", "example_bot"),
        gw_bot_identity=lambda slot: {"username": "gw_example_bot"} if slot == 2 else {},
        link_server_bot=lambda: {"username": kw.get("server", "srv_example_bot")},
        db=SimpleNamespace(get_client=lambda i: clients.get(i)),
        agent=SimpleNamespace(identity=SimpleNamespace(get=lambda pid: who if pid == 1 else (_ for _ in ()).throw(KeyError(pid)))))


def test_screens_of_the_server_bot_are_start_links_and_need_its_name():
    h = hr.of(_services())
    assert h("slot", 2) == "https://t.me/example_bot?start=gw-2"
    assert h("profile", 5) == "https://t.me/example_bot?start=cl-5"
    assert h("device", 9) == "https://t.me/example_bot?start=dev-9"
    assert h("drift", 2) == "https://t.me/example_bot?start=list-drift-2"
    assert hr.of(_services(bot=""))("slot", 2) is None


def test_the_start_links_are_the_former_ones():
    former = words.t_me("example_bot")
    for kind in ("slot", "profile", "device"):
        assert hr.of(_services())(kind, 3) == former(kind, 3)


def test_a_chat_of_another_bot_is_linked_by_its_name_only_when_known():
    h = hr.of(_services())
    assert h("gateway_bot", 2) == "https://t.me/gw_example_bot"
    assert h("gateway_bot", 3) is None and h("gateway_bot", 0) is None
    assert h("server_bot", 0) == "https://t.me/srv_example_bot"
    assert hr.of(_services(server="bad name"))("server_bot", 0) is None
    assert hr.of(SimpleNamespace(bot_username="x"))("server_bot", 0) is None        # у сервера такой метки нет


def test_a_person_is_linked_by_the_account_name_and_by_number_until_it_is_known():
    assert hr.of(_services(username="@owner_test"))("profile_tg", 5) == "https://t.me/owner_test"
    assert hr.of(_services())("profile_tg", 5) == "tg://user?id=7101"
    assert hr.of(_services())("profile_tg", 6) is None and hr.of(_services())("profile_tg", 99) is None
    assert hr.of(_services(handle="holder_test"))("participant_tg", 1) == "https://t.me/holder_test"
    assert hr.of(_services())("participant_tg", 1) == "tg://user?id=7001"
    assert hr.of(_services())("participant_tg", 4) is None


def test_a_snapshot_is_linked_by_its_key_under_the_name_of_the_bot():
    """Снимок списка, записанный местом выпуска: номер метки — ключ снимка (`listlink.snap_ref`), адрес —
    экран «весь список» по ключу; без имени бота или с номером не из ключа — ссылки нет."""
    from awgbot.common import listlink
    ident = listlink.snap_ref("a1b2c3d4e5")
    assert hr.of(_services())("snap", ident) == "https://t.me/example_bot?start=list-snap-a1b2c3d4e5"
    assert hr.of(_services(bot=""))("snap", ident) is None
    assert hr.of(_services())("snap", 0) is None and hr.of(_services())("snap", -3) is None


def test_an_unknown_kind_has_no_address():
    assert hr.of(_services())("nothing", 1) is None


def test_every_kind_the_templates_mark_has_an_address_rule():
    """Вид метки — первым аргументом-литералом у `ref`, `link`, `account_link`, `chat_ref`."""
    used: dict[str, str] = {}
    for path in sorted(RENDER.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            first = node.args[0]
            if name in REF_CALLS and isinstance(first, ast.Constant) and isinstance(first.value, str):
                used.setdefault(first.value, f"{path.name}:{node.lineno}")
    assert used, "меток в шаблонах не найдено — разбор слеп"
    unknown = {kind: where for kind, where in used.items() if kind not in KNOWN}
    assert not unknown, f"вид метки без правила адреса: {unknown}"
