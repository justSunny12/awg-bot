"""Текущее значение в приглашении к вводу по образцу — в формате ввода и
моноширинным: показанное и отправленное обратно, оно проходит настоящий разбор
и даёт то же значение. Здесь — форматтеры и тексты по отдельности (пояса,
секунды, терабайты, слова вместо значения); путь через обработчики — e2e
test_prompt_typed_roundtrip.

Цена ошибки: приглашение копируют касанием — значение в виде показа («12.11
18:00», «1 ТБ», «20:00 (UTC+5)») разбор не примет или примет как другое."""
from __future__ import annotations

import datetime
import html
import re
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from awgbot.bot import texts
from awgbot.bot.inputs import TRAFFIC_GB_MAX, parse_uint
from awgbot.bot.texts.admin import profiles
from awgbot.bot.texts.fmt import gb_typed
from awgbot.domain.services.traffic import bonus
from awgbot.util import timeutil

G = 1024 ** 3
_NOW = re.compile(r"сейчас <code>(.*?)</code>", re.S)
_CODE = re.compile(r"<code>(.*?)</code>", re.S)


def _typed(text: str) -> str:
    """То, что человек введёт, скопировав показанное: моноширинные части строки «сейчас …» через пробел
    (у срока и списка — одна часть, у расписания и бонуса — две: «день час», «10% 50»)."""
    line = next((ln for ln in text.split("\n") if "сейчас " in ln), "")
    parts = _CODE.findall(line.split("сейчас ", 1)[-1])
    assert parts, text
    return html.unescape(" ".join(parts))


# ── дата и время ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("zone", ["Europe/Moscow", "Asia/Yekaterinburg", "Europe/Berlin", "America/New_York"])
@pytest.mark.parametrize("moment", [
    (2026, 11, 12, 18, 0, 0), (2026, 7, 1, 9, 5, 37), (2027, 1, 1, 0, 0, 0), (2030, 12, 31, 23, 59, 59)])
def test_a_moment_in_input_form_parses_back_to_the_same_moment(monkeypatch, zone, moment):
    """Пояс показа любой (и с летним временем): строка — стенные часы этого
    пояса, parse_dt_sec читает их в нём же; секунды — только ненулевые."""
    monkeypatch.setattr(timeutil, "TZ", ZoneInfo(zone))
    dt = datetime.datetime(*moment, tzinfo=ZoneInfo(zone))
    shown = timeutil.fmt_dt_input(dt)
    assert re.fullmatch(r"\d\d\.\d\d\.\d{4} \d\d:\d\d(:\d\d)?", shown), shown
    assert shown.count(":") == (2 if dt.second else 1), shown
    assert timeutil.parse_dt_sec(shown) == dt


def test_a_moment_stored_in_another_offset_is_shown_in_the_display_zone(monkeypatch):
    """Хранение — UTC+3, ввод — пояс показа: показанное — его стенные часы."""
    monkeypatch.setattr(timeutil, "TZ", ZoneInfo("Asia/Yekaterinburg"))
    iso = "2026-11-12T18:00:00+03:00"
    assert timeutil.iso_dt_input(iso) == "12.11.2026 20:00"
    assert timeutil.parse_dt_sec(timeutil.iso_dt_input(iso)) == timeutil.parse_iso(iso)
    assert timeutil.iso_dt_input("мусор", "?") == "?" and timeutil.iso_dt_input("") == ""


def _client(**kw):
    base = dict(name="Ксюша", period_start="2026-09-15T12:00:37+03:00", period_end="2027-10-15T18:30:00+03:00",
                device_limit=3, traffic_limit=0)
    base.update(kw)
    return SimpleNamespace(**base)


def test_period_prompts_show_the_bounds_in_input_form():
    c = _client()
    for prompt, iso in ((profiles.period_start_prompt(c), c.period_start),
                        (profiles.period_end_prompt(c), c.period_end)):
        assert timeutil.parse_dt_sec(_typed(prompt)) == timeutil.parse_iso(iso), prompt
        assert "ДД.ММ.ГГГГ ЧЧ:ММ" in prompt


def test_period_prompts_keep_words_for_no_value():
    c = _client(period_start=None, period_end=None)
    assert "сейчас —" in profiles.period_start_prompt(c)
    assert "сейчас бессрочно" in profiles.period_end_prompt(c)
    assert "<code>" not in profiles.period_end_prompt(c).split("\n")[0]


# ── лимиты ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("gb", [1, 50, 1024, 1536, TRAFFIC_GB_MAX])
def test_whole_gigabytes_are_shown_as_the_number_the_input_takes(gb):
    """«1 ТБ» экрана — «1024» в приглашении: ввод — целые ГБ, без разрядов."""
    shown = gb_typed(gb * G)
    assert shown == f"<code>{gb}</code> ГБ", shown
    assert parse_uint(re.search(r"<code>(\d+)</code>", shown).group(1), 0, TRAFFIC_GB_MAX) * G == gb * G


def test_a_fractional_limit_is_not_offered_for_copying():
    """Не целое число ГБ ввод не примет — значение как на экранах, без <code>:
    копировать нечего, а «1,5» молча округлённым не уйдёт."""
    shown = gb_typed(int(1.5 * G))
    assert "<code>" not in shown and shown == "1,5 ГБ", shown


def test_profile_limit_prompts_show_numbers_and_keep_infinity_a_word():
    c = _client(device_limit=7, traffic_limit=2048 * G)
    assert parse_uint(_typed(profiles.devs_limit_other_prompt(c))) == 7
    assert parse_uint(_typed(profiles.traffic_limit_other_prompt(c)), 0, TRAFFIC_GB_MAX) == 2048
    free = _client(device_limit=0, traffic_limit=0)
    assert "сейчас ∞" in profiles.devs_limit_other_prompt(free)
    assert "сейчас ∞ в месяц" in profiles.traffic_limit_other_prompt(free)


def test_device_traffic_prompt_of_the_admin_shows_gigabytes():
    shown = texts.device_limit_other_prompt(2048 * G, "Телефон", 1024 * G)
    assert parse_uint(_typed(shown), 0, TRAFFIC_GB_MAX) == 1024, shown
    assert "сейчас ∞" in texts.device_limit_other_prompt(0, "Телефон", 0)


# ── настройки ────────────────────────────────────────────────────────────────

def test_hour_setting_is_shown_as_the_hour_number():
    """Тихие часы: ввод — час 0–23, а не «20:00 (UTC+5)»."""
    prompt = texts.settings_prompt("quiet_hours.quiet_hours_start", 20)
    assert _typed(prompt) == "20" and "20:00" not in prompt, prompt


@pytest.mark.parametrize("key, value, tail", [
    ("app.scheduler.monitor_minutes", 3, " мин"),
    ("resource_alerts.thresholds_percent.cpu", 80, "%"),
    ("app.client_config.mtu", 1376, ""),
])
def test_number_setting_is_monospaced_with_its_unit_outside(key, value, tail):
    prompt = texts.settings_prompt(key, value)
    assert f"сейчас <code>{value}</code>{tail}" in prompt, prompt


def test_dns_pair_is_one_copyable_value():
    from awgbot.bot.handlers.settingscore import _validate_server_value
    prompt = texts.settings_prompt("app.client_config.dns1", "10.8.1.1, 198.51.100.53")
    typed = _typed(prompt)
    assert typed == "10.8.1.1, 198.51.100.53" and prompt.count("<code>") == 1, prompt
    assert _validate_server_value("app.client_config.dns1", typed) == (True, "")


@pytest.mark.parametrize("spec", [bonus.BonusSpec("gb", gb=50), bonus.BonusSpec("pct", pct=10),
                                  bonus.BonusSpec("pct_cap", pct=10, cap=50)])
def test_bonus_is_shown_in_its_input_form(spec):
    assert bonus.parse(_typed(texts.bonus_prompt(str(spec.stored())))) == spec


def test_bonus_off_is_a_word():
    assert "сейчас выкл" in texts.bonus_prompt("0")


def test_backup_schedule_is_shown_as_day_and_hour():
    prompt = texts.backup_when_prompt(5, 3)
    day, hour = (int(x) for x in _typed(prompt).split())
    assert (day, hour) == (5, 3), prompt


def test_ssh_port_is_monospaced():
    from awgbot.bot import roles
    assert parse_uint(_typed(texts.ssh_port_ask(2222, roles.MAIN))) == 2222
    assert parse_uint(_typed(texts.ssh_port_ask(2222, roles.GATEWAY))) == 2222


def test_the_whole_subnet_list_fits_in_one_message():
    """Предел слота — 64 подсети: весь список в приглашении без «[+N]» и в пределах сообщения."""
    from awgbot.util.textfmt.atoms import TEXT_MAX
    nets = [f"192.168.{i}.0/24" for i in range(64)]
    st = {"gateway": SimpleNamespace(id=1, label="", lan_subnets=nets, lan_mode=0),
          "device": SimpleNamespace(name="NASPi"), "lan_twins": [], "peer_nets": []}
    prompt = texts.gateway_lan_text(st)
    assert _typed(prompt).split() == nets and "[+" not in prompt
    assert len(prompt) <= TEXT_MAX


# ── вид на экране: читается как показ, моноширинным — только вводимое ─────────

def test_the_shown_value_reads_like_the_screen_and_only_the_typed_parts_are_monospace():
    """Решение владельца: значение в приглашении читается как на экранах (с единицей, «:00», меткой пояса),
    а моноширинными остаются только части, которые вводят, — касание копирует их, остальное — подпись."""
    tz = timeutil.tz_tail()
    head = lambda text: text.split("\n")[0]                                     # noqa: E731
    assert head(texts.settings_prompt("quiet_hours.quiet_hours_start", 20)).endswith(f"сейчас <code>20</code>:00{tz}")
    assert head(texts.settings_prompt("quiet_hours.quiet_hours_start", 7)).endswith(f"сейчас <code>07</code>:00{tz}")
    assert head(texts.backup_when_prompt(1, 12)).endswith(f"сейчас <code>1</code>-е, <code>12</code>:00{tz}")
    assert head(texts.bonus_prompt("100")).endswith("сейчас <code>100</code> ГБ")
    assert head(texts.bonus_prompt("10%")).endswith("сейчас <code>10%</code> лимита")
    assert head(texts.bonus_prompt("10% 50")).endswith("сейчас <code>10%</code> лимита, не более <code>50</code> ГБ")


def test_the_period_bound_carries_the_zone_label_outside_the_typed_part():
    c = _client()
    line = profiles.period_end_prompt(c).split("\n")[0]
    typed = _typed(line)
    assert line.endswith(f"сейчас <code>{typed}</code>{timeutil.tz_tail(timeutil.parse_iso(c.period_end))}"), line
    assert "UTC" not in typed
