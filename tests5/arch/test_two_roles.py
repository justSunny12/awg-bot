"""Ролей установки две — сервер и шлюз; классов подключений к агенту два — терминал и бот.

Объявление операций модуля (`SERVED`) называет только эти роли; провод агента не знает класса
и актора, которых нет в поставке; формы актора, буквы части в идентификаторе запроса и раздела
настроек для третьей роли нет.

Цена ошибки: роль или класс без своей сборки и своего юнита остаются в договорах — диспетчер
регистрирует операции для части, которой нет, а слушатель держит для неё потоки и пускает её
актора.
"""
from __future__ import annotations

import importlib
from typing import get_args

from awgbot.agent import serve
from awgbot.agent.kernel import wiring
from awgbot.common import conflayout, log
from awgbot.proto.types import SHAPES, Actor
from tests5.kit.arch import ROOT

ROLES = {"server", "gateway"}


def _served() -> dict[str, dict[str, frozenset[str]]]:
    out = {}
    for path in sorted((ROOT / "awgbot" / "agent").rglob("api.py")):
        rel = path.relative_to(ROOT).with_suffix("")
        mod = importlib.import_module(".".join(rel.parts))
        if hasattr(mod, "SERVED"):
            out[str(rel)] = mod.SERVED
    return out


def test_the_installation_roles_are_the_server_and_the_gateway():
    assert set(get_args(wiring.Role)) == ROLES


def test_every_contract_serves_only_the_two_roles():
    served = _served()
    assert len(served) >= 20, "договоры модулей не найдены — проверка пуста"
    extra = {rel: sorted(set(s) - ROLES) for rel, s in served.items() if set(s) - ROLES}
    assert not extra, f"операции объявлены для роли вне поставки: {extra}"


def test_the_agent_wire_knows_the_terminal_and_the_bot_only():
    assert serve.CLASSES == {"cli", "bot"}
    assert set(serve.ACTORS) == set(serve.SHARES) == set(serve.CLASSES)
    assert set().union(*serve.VIA_CLASSES.values()) <= serve.CLASSES


def test_the_actor_shape_takes_people_and_the_agent_but_no_third_part():
    ok = SHAPES[Actor]
    assert all(ok(a) for a in ("telegram:100200300", "cli:root", "adapter:telegram", "system:sched"))
    assert not any(ok(a) for a in ("open:reserve", "guest:main", "guest:1"))


def test_no_request_letter_and_no_settings_row_for_a_third_part():
    assert set(log.LETTERS) == {"bot", "agent", "core", "cli"}
    assert all(not (stem == "app" and path == "guest") for stem, path, *_ in conflayout.ROWS)
