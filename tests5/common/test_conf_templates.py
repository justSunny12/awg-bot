"""Шаблоны поставки `conf/agent/*.yaml`, `conf/bot/*.yaml`: каждый файл агента — файл раскладки,
каждый ключ в них объявлен; файл показа бота несёт только публичное имя и описания.

Цена ошибки: ключ шаблона без объявления ложится на каждую новую установку, его никто не читает,
а администратор правит его в уверенности, что правка действует; сверка при старте называет его
незнакомым на каждом хосте.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.conf import Files
from tests5.common._declared import ROOT, declared

CONF = ROOT / "conf"


@pytest.fixture(scope="module")
def table():
    decls = declared()
    files = Files(CONF)
    files.declare(list(decls.values()))
    return decls, files


def test_every_agent_template_is_a_file_of_the_layout(table):
    _, files = table
    shipped = {f"agent/{p.name}" for p in (CONF / "agent").glob("*.yaml")}
    assert len(shipped) >= 10, "шаблонов агента не нашли — проверка устарела"
    assert shipped == set(files.files()), "шаблон вне раскладки или файл раскладки без шаблона"
    assert files.broken() == {}


def test_every_key_of_the_agent_templates_is_declared(table):
    decls, files = table
    unknown = sorted(f"{name}: {key}" for name, content in files.files().items() for key in content
                     if key not in decls)
    assert unknown == []


def test_the_bot_display_template_carries_only_the_public_name_and_descriptions():
    import yaml
    got = yaml.safe_load((CONF / "bot" / "display.yaml").read_text(encoding="utf-8"))
    assert list(got) == ["bot_identity"]
    assert sorted(got["bot_identity"]) == ["description", "name", "short_description"]
    assert sorted(p.name for p in (CONF / "bot").iterdir()) == ["display.yaml"]


def test_the_host_addresses_of_the_template_are_absent_rather_than_empty(table):
    """Пустая строка адреса не проходит сверку значения при старте агента; ключ без значения —
    это «не задано», как без ключа."""
    _, files = table
    net = files.files()["agent/network.yaml"]
    assert net["app.network.server_host"] is None and net["app.network.self_host"] is None
