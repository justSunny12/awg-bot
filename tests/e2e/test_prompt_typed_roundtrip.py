"""E2E: приглашение к вводу по образцу показывает текущее значение в формате
ввода — его копируют касанием и отправляют обратно (с правкой или без). Здесь
каждое такое приглашение проходит настоящим путём: кнопка → приглашение →
значение из «сейчас <code>…</code>» отправлено как ввод → настоящий разбор и
запись → значение то же, что было.

Цена ошибки: приглашение показывает «12.11 18:00», а ждёт «ДД.ММ.ГГГГ ЧЧ:ММ» —
скопированное значение не проходит разбор; хуже — проходит, но означает
другое (секунды срока, «1 ТБ» вместо 1024 ГБ, часы «20:00» вместо часа 20,
обрезанный «[+N]» список подсетей, который заменяется целиком), и повторная
отправка показанного тихо меняет настройку. Вид приглашений целиком — эталоны
adm.cl.period*, adm.cl.devs.other, adm.cl.traffic.other, adm.set.*.
"""
from __future__ import annotations

import datetime
import html
import re
import shutil

import pytest

from awgbot.bot.callbacks import ClientCB, PresetCB, SetCB
from awgbot.bot.handlers import admin as ah
from awgbot.bot.handlers import settings as sh
from awgbot.bot.handlers.admin import devcards as adm_devices
from awgbot.common import config, settings
from awgbot.domain.services.traffic import bonus
from awgbot.util import timeutil
from tests import conftest
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState, restore_settings

pytestmark = pytest.mark.e2e
ADMIN = config.ADMIN_ID


def _admin(services) -> Thin:
    """Обработчик над агентом от администратора — агент знает его, как после старта службы."""
    services.ensure_admin_client()
    return Thin(services, config.ADMIN_ID, role="admin")
G = 1024 ** 3
_CODE = re.compile(r"<code>(.*?)</code>", re.S)


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


def _amsg(bot, text=""):
    return FakeMessage(text=text, chat_id=ADMIN, user_id=ADMIN, bot=bot)


def _shown_value(*msgs) -> str:
    """Значение из «сейчас <code>…</code>» последнего приглашения среди
    сообщений, как его скопирует касание (без разметки)."""
    texts = [str(s[1]) for m in msgs for s in m.sent if s[1] and "сейчас" in str(s[1])]
    assert texts, [m.sent for m in msgs]
    line = next((ln for ln in texts[-1].split("\n") if "сейчас " in ln), "")
    parts = _CODE.findall(line.split("сейчас ", 1)[-1])
    assert parts, f"текущее значение не моноширинным: {texts[-1]}"
    return html.unescape(" ".join(parts))        # вводимые части через пробел: «1 12», «10% 50»


@pytest.fixture()
def conf(tmp_path):
    """Своя копия conf: запись настоящая (YAML), соседи по процессу её не видят."""
    for f in conftest._CONF_COPY.glob("*.yaml"):
        shutil.copy2(f, tmp_path / f.name)
    settings.init(tmp_path)
    yield tmp_path
    restore_settings()


# ── период профиля ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("start, end", [
    # секунды хранения — в показанном значении: разбор их принимает, срок не сдвигается
    ((2026, 9, 15, 12, 0, 37), (2027, 10, 15, 18, 30, 5)),
    # полночь и ровные минуты — без секунд, время всё равно в строке
    ((2026, 9, 15, 0, 0, 0), (2027, 1, 1, 0, 0, 0)),
])
async def test_period_shown_in_the_prompt_comes_back_as_the_same_moments(
        services, fake_bot, make_active_client, start, end):
    c = make_active_client("Ксюша", tg_id=4511, period_kind="month")
    s0 = datetime.datetime(*start, tzinfo=timeutil.TZ)
    e0 = datetime.datetime(*end, tzinfo=timeutil.TZ)
    services.db.update_client_fields(c.id, period_start=timeutil.to_iso(s0), period_end=timeutil.to_iso(e0))
    st = FakeState()
    cb, nav = _acb(fake_bot)
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    await Thin(services, ADMIN, role="admin")(ah.edit_period_start, cb, ClientCB(action="edit_period", client_id=c.id),
                                              state=st)
    typed_start = _shown_value(nav)
    assert re.fullmatch(r"\d\d\.\d\d\.\d{4} \d\d:\d\d(:\d\d)?", typed_start), typed_start
    m1 = _amsg(fake_bot, typed_start)
    await _admin(services)(ah.edit_period_start_apply, m1, state=st)
    typed_end = _shown_value(m1)
    m2 = _amsg(fake_bot, typed_end)
    await _admin(services)(ah.edit_period_end_apply, m2, state=st)
    fresh = services.db.get_client(c.id)
    assert timeutil.parse_iso(fresh.period_start) == s0, (typed_start, fresh.period_start)
    assert timeutil.parse_iso(fresh.period_end) == e0, (typed_end, fresh.period_end)


async def test_open_ended_period_end_stays_a_word(services, fake_bot, make_active_client):
    """«бессрочно» — словом, не моноширинным: вводом его не задают (кнопка «∞»)."""
    c = make_active_client("Ксюша", tg_id=4512, period_kind="month")
    services.db.update_client_fields(c.id, period_end=None)
    st = FakeState()
    cb, nav = _acb(fake_bot)
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    await Thin(services, ADMIN, role="admin")(ah.edit_period_start, cb, ClientCB(action="edit_period", client_id=c.id),
                                              state=st)
    m1 = _amsg(fake_bot, _shown_value(nav))
    await _admin(services)(ah.edit_period_start_apply, m1, state=st)
    prompt = [str(s[1]) for s in m1.sent if "Окончание" in str(s[1])][-1]
    assert "сейчас бессрочно" in prompt, prompt


# ── лимиты профиля и устройства ─────────────────────────────────────────────

async def test_device_limit_shown_comes_back_unchanged(services, fake_bot, make_active_client):
    c = make_active_client("Ксюша", tg_id=4513, device_limit=7)
    st = FakeState()
    cb, nav = _acb(fake_bot)
    await _admin(services)(ah.edit_limit_preset, cb, PresetCB(kind="cli_devs", ref=c.id, val=-1), state=st)
    typed = _shown_value(nav)
    assert typed == "7"
    await _admin(services)(ah.edit_limit_apply, _amsg(fake_bot, typed), state=st)
    assert services.db.get_client(c.id).device_limit == 7


@pytest.mark.parametrize("limit_gb", [50, 1024, 1536])
async def test_profile_traffic_shown_in_gb_comes_back_unchanged(services, fake_bot, make_active_client, limit_gb):
    """От терабайта экраны пишут «1 ТБ», «1,5 ТБ» — ввод ждёт целые ГБ: в
    приглашении «1024», «1536»."""
    c = make_active_client("Ксюша", tg_id=4514, traffic_limit=limit_gb * G)
    st = FakeState()
    cb, nav = _acb(fake_bot)
    await _admin(services)(ah.edit_traffic_preset, cb, PresetCB(kind="cli_traffic", ref=c.id, val=-1), state=st)
    typed = _shown_value(nav)
    assert typed == str(limit_gb), typed
    await _admin(services)(ah.edit_traffic_apply, _amsg(fake_bot, typed), state=st)
    assert services.db.get_client(c.id).traffic_limit == limit_gb * G


async def test_device_traffic_shown_in_gb_comes_back_unchanged(services, fake_bot, fake_awg, make_active_client):
    c = make_active_client("Ксюша", tg_id=4515, traffic_limit=2048 * G)
    dev_id = services.add_device(c.id, "Телефон").device_id
    services.set_device_traffic_limit(dev_id, 1024 * G)
    st = FakeState()
    cb, nav = _acb(fake_bot)
    from tests.botagent import Thin
    services.ensure_admin_client()
    await Thin(services, ADMIN, role="admin")(adm_devices.device_limit_preset, cb,
                                              PresetCB(kind="devlimit", ref=dev_id, val=-1), state=st)
    typed = _shown_value(nav)
    assert typed == "1024", typed
    await _admin(services)(ah.edit_traffic_apply, _amsg(fake_bot, typed), state=st)
    assert services.db.get_device(dev_id).traffic_limit == 1024 * G


# ── настройки ────────────────────────────────────────────────────────────────

async def _settings_roundtrip(services, bot, sec: str, key: str) -> str:
    st = FakeState()
    cb, nav = _acb(bot)
    await sh.edit_value(cb, SetCB(sec=sec, act="edit", key=key), st, services)
    typed = _shown_value(nav)
    msg = _amsg(bot, typed)
    await sh.receive_value(msg, st, services)
    assert await st.get_state() is None, f"показанное «{typed}» не принято: {msg.sent}"
    return typed


@pytest.mark.parametrize("sec, key, value, typed", [
    ("mon", "app.scheduler.monitor_minutes", 7, "7"),
    ("notify", "resource_alerts.thresholds_percent.cpu", 85, "85"),
    # час, а не «22:00 (UTC+5)»: ввод — номер часа
    ("notify", "quiet_hours.quiet_hours_start", 22, "22"),
    ("subs", "grace.grace_days", 4, "4"),
])
async def test_number_setting_shown_comes_back_unchanged(services, fake_bot, conf, sec, key, value, typed):
    settings.set_value(key, value)
    assert await _settings_roundtrip(services, fake_bot, sec, key) == typed
    assert settings.get(key) == value


async def test_backup_schedule_shown_as_day_and_hour_comes_back_unchanged(services, fake_bot, conf):
    settings.set_value("app.scheduler.backup_day", 5)
    settings.set_value("app.scheduler.backup_hour", 3)
    assert await _settings_roundtrip(services, fake_bot, "backup", "backup_when") == "5 03"     # «5-е, 03:00»: вводимые части
    assert (settings.get_int("app.scheduler.backup_day"), settings.get_int("app.scheduler.backup_hour")) == (5, 3)


@pytest.mark.parametrize("stored, typed", [(50, "50"), ("10%", "10%"), ("10% 50", "10% 50")])
async def test_bonus_shown_in_its_input_form_comes_back_unchanged(services, fake_bot, conf, stored, typed):
    settings.set_value(bonus.SETTING, stored)
    assert await _settings_roundtrip(services, fake_bot, "subs", bonus.SETTING) == typed
    assert bonus.current(settings) == bonus.parse(typed)


async def test_bonus_off_stays_a_word(services, fake_bot, conf):
    settings.set_value(bonus.SETTING, 0)
    st = FakeState()
    cb, nav = _acb(fake_bot)
    await sh.edit_value(cb, SetCB(sec="subs", act="edit", key=bonus.SETTING), st, services)
    prompt = [str(s[1]) for s in nav.sent if s[0] == "edit_text"][-1]
    assert "сейчас выкл" in prompt, prompt


async def test_two_dns_shown_as_one_copyable_value_come_back_unchanged(services, fake_bot, conf, monkeypatch):
    """Пара адресов — одним моноширинным куском «a, b»: касание копирует оба,
    ввод «a, b» разбирается в те же два поля."""
    monkeypatch.setattr(services, "server_screen", lambda: {
        "host": "h", "name": "n", "dns": "10.8.1.1", "mtu": 1376, "keepalive": "25",
        "iface": "awg0", "port": 1, "subnet": "s", "kernel": "", "generation": 1})
    settings.set_value("app.client_config.dns1", "10.8.1.1")
    settings.set_value("app.client_config.dns2", "198.51.100.53")
    typed = await _settings_roundtrip(services, fake_bot, "srv", "app.client_config.dns1")
    assert typed == "10.8.1.1, 198.51.100.53", typed
    assert (settings.get("app.client_config.dns1"), settings.get("app.client_config.dns2")) == \
        ("10.8.1.1", "198.51.100.53")
