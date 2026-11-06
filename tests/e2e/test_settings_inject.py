"""Настройки: что из нажатия и ввода администратора уходит в файл настроек.

Тумблер получает ключ из кнопки (колбэк — данные клиента Telegram): нажатие с
чужим ключом не должно записать «вкл/выкл» поверх строки, числа или целого
раздела — например подменить адрес сервера или каталог конфигов значением
`True`. Ввод DNS пользователей идёт строкой в конфиги устройств и в app.yaml:
адрес IPv6 с «зоной» (`fd00::1%$(id)`, `fd00::1%"x`) — любые знаки, и кавычка
в нём обрывает значение у тех, кто читает app.yaml по кавычкам.
"""
from __future__ import annotations

import pytest

from awgbot.bot.handlers import settingscore as core
from awgbot.common import config, settings
from tests.conftest import FakeCallback, FakeMessage

pytestmark = pytest.mark.e2e
ADMIN = config.ADMIN_ID


class _Hooks:
    """Экран раздела после нажатия — только отметка, что его нарисовали."""

    def __init__(self):
        self.rendered = []

    async def render(self, cb, services, sec):
        self.rendered.append(sec)

    def email_offer_kb(self, sec):                # тумблер почты здесь не нажимается
        raise AssertionError("не тот тумблер")


@pytest.fixture
def store(monkeypatch):
    """Настройки в памяти: `get`, `get_bool` (настоящий, поверх `get`) и `set_value`."""
    data: dict = {}
    monkeypatch.setattr(settings, "get", lambda k, d=None: data.get(k, d))
    monkeypatch.setattr(settings, "set_value", lambda k, v: data.__setitem__(k, v) or [k])
    return data


def _cb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot)


@pytest.mark.parametrize("key, held", [
    ("app.network.server_host", "vpn.example.org"),
    ("app.awg.conf_dir", "/etc/amnezia/amneziawg"),
    ("app.network.server_port", 443),
    ("app.client_config", {"dns1": "10.8.1.1"}),
    ("app.client_config.dns1", "10.8.1.1"),
], ids=["host", "path", "number", "section", "address"])
async def test_a_toggle_with_a_foreign_key_does_not_overwrite_the_value(services, fake_bot, store, key, held):
    """Ключ из кнопки, под которым не тумблер, — значение на месте, раздел не
    перерисован, но на нажатие ответ дан (иначе у человека крутится часик)."""
    store[key] = held
    hooks, cb = _Hooks(), _cb(fake_bot)
    await core.toggle_bool(cb, services, hooks, key, "srv")
    assert store[key] == held, f"{key} переписан тумблером: {store[key]!r}"
    assert hooks.rendered == [], "раздел перерисован, будто тумблер сработал"
    assert len(cb.answers) == 1, f"нажатие осталось без ответа: {cb.answers}"


@pytest.mark.parametrize("held, want", [
    (True, False), (False, True), ("on", False), ("1", False), ("off", True), ("no", True), (None, False),
], ids=["true", "false", "on", "1", "off", "no", "absent"])
async def test_a_real_toggle_still_flips_including_hand_written_words(services, fake_bot, store, held, want):
    """Тумблер, записанный bool или словом руками (`on`, `1`, `off`), — по-
    прежнему переворачивается; не записанный — от своего умолчания."""
    key = "notifications.quiet_hours"
    if held is not None:
        store[key] = held
    hooks, cb = _Hooks(), _cb(fake_bot)
    await core.toggle_bool(cb, services, hooks, key, "ntf")
    assert store[key] is want, f"{held!r} → {store.get(key)!r}"
    assert hooks.rendered == ["ntf"] and len(cb.answers) == 1


@pytest.mark.parametrize("raw", ["fd00::1%$(id)", 'fd00::1%"x', "fe80::1%eth0", "10.8.1.1, fd00::1%x"])
def test_client_dns_with_an_ipv6_zone_is_refused(raw):
    ok, why = core._validate_server_value("app.client_config.dns1", raw)
    assert not ok and "не IP-адрес" in why, (raw, ok, why)


@pytest.mark.parametrize("raw", ["fd00::1", "2606:4700:4700::1111", "10.8.1.1, 1.1.1.1"])
def test_client_dns_without_a_zone_still_passes(raw):
    assert core._validate_server_value("app.client_config.dns1", raw) == (True, "")
