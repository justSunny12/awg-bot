"""Таблица допустимого модуля настроек агента — та же, что у ввода в чате.

Агент проверяет каждую запись сам, а бот по-прежнему проверяет ввод со своими словами. Таблица
агента и проверки бота живут в разных частях; здесь сверяется, что они не разошлись:

- числа разделов: пределы `BOUNDS` модулей разделов и ролевых разделов (`texts.SETTINGS_BOUNDS`) —
  в единицах файла (ввод в минутах × множитель хранения); ряды кнопок-циклов — внутри пределов;
- ряды кнопок РФ-доступа (циклы и выбор) и расписание проверки обновлений — ряды таблицы;
- тумблеры разделов — тумблеры таблицы; каждый ключ, который разделы пишут, в таблице есть;
- слова: на тех же образцах проверка агента пропускает ровно то, что пропускает ввод бота (домен,
  имя сервера, адреса резолвера, адрес почты); добавка — тем же правилом, что у модуля трафика.

Цена ошибки: предел, который знал только бот, — агент примет с провода то, чего чат не пускал; ряд,
которого агент не знает, — кнопка в чате молча перестанет работать.
"""
from __future__ import annotations

import pytest

from awgbot.agent.settings import _ranges
from awgbot.agent.settings.model import Value
from awgbot.agent.settings.ops import Settings
from awgbot.bot import sections, texts
from awgbot.bot.handlers import settingscore as core
from awgbot.bot.handlers.settings import cycles
from awgbot.infra import mail
from tests.unit.test_agent_settings import _Conf, _Traffic

pytestmark = pytest.mark.unit

RULES = _ranges.RULES


def _bounded_keys():
    for mod in sections.MODULES:
        for key, (lo, hi, _label, _unit) in mod.BOUNDS.items():
            yield key, lo, hi, sections.scale(key)
    for key, (lo, hi, _label, _unit) in texts.SETTINGS_BOUNDS.items():
        yield key, lo, hi, 1


@pytest.mark.parametrize("key, lo, hi, k", list(_bounded_keys()), ids=lambda x: str(x))
def test_number_bounds_are_the_bounds_of_the_chat_input_in_file_units(key, lo, hi, k):
    rule = RULES[key]
    assert (rule.kind, rule.lo, rule.hi) == ("int", lo * k, hi * k), key


def test_backup_day_and_hour_take_what_the_one_line_input_takes():
    assert (RULES["app.scheduler.backup_day"].lo, RULES["app.scheduler.backup_day"].hi) == (1, 28)
    assert (RULES["app.scheduler.backup_hour"].lo, RULES["app.scheduler.backup_hour"].hi) == (0, 23)


def test_cycle_rows_of_sections_fit_the_table():
    s = Settings(conf=_Conf())
    for mod in sections.MODULES:
        for key, row in mod.CYCLES.items():
            for value in row:
                assert s.set(key, str(value)).key == key


def test_routing_rows_are_the_rows_of_the_table():
    assert set(RULES["app.routing.lists_refresh_hours"].choices) == set(cycles._CYCLES["app.routing.lists_refresh_hours"]) \
        | {3, 6, 12, 24}
    for setting, row in cycles._RT_MON_PICKS.values():
        assert set(RULES[setting].choices) == {int(v) for v in row} == set(cycles._CYCLES[setting])


def test_the_update_schedule_row_is_the_row_of_the_section():
    assert RULES["updates.poll_schedule"].choices == tuple(texts.UPDATE_SCHEDULE_CYCLE)


def test_every_key_the_sections_write_is_in_the_table():
    from awgbot.bot.roles import GATEWAY, MAIN
    for mod in sections.MODULES:
        for key in mod.KEYS:
            if key == "backup_when":                   # день и час одним вводом — два ключа ниже
                continue
            assert key in RULES, f"{mod.ID}: ключ {key} пишется из раздела, а в таблице агента его нет"
    for br in (MAIN, GATEWAY):
        for key in (br.keys.monitor_minutes, br.keys.outage, br.keys.outage_loud):
            assert key in RULES
    assert set(texts.SETTINGS_TEXT) - set(RULES) == {"app.firewall.ssh_allow"}   # список пишет фильтр, не настройка


def test_toggles_of_the_sections_are_toggles_of_the_table():
    for mod in sections.MODULES:
        for key in mod.KEYS:
            default = sections.default(key)
            if isinstance(default, bool) or key.startswith("notifications.client_events."):
                assert RULES[key].kind == "bool", key


# ── слова: проверка агента = проверка ввода бота ────────────────────────────

_SAMPLES = ["203.0.113.10", "vpn.example.org", "не адрес", "", "10.8.1.300", "a" * 64, "a" * 65, "192.0.2.1",
            "fd00::1", "2606:4700:4700::1111", "fe80::1%eth0", "fd00::1%$(id)", "-bad-.example.org", "x.y",
            "1.2.3.4.5", "999.1.1.1", "host_name.example.org"]


@pytest.mark.parametrize("key", ["app.network.server_host", "app.client_config.server_name"])
@pytest.mark.parametrize("text", _SAMPLES)
def test_server_words_pass_the_agent_exactly_when_they_pass_the_chat(key, text):
    bot_ok, _ = core._validate_server_value(key, text)
    assert (_ranges.parse(key, RULES[key], text) == text if bot_ok else _raises(key, text)), (key, text)


@pytest.mark.parametrize("text", _SAMPLES + ["192.0.2.1, 192.0.2.2", "192.0.2.1 192.0.2.2"])
def test_resolver_addresses_pass_the_agent_as_the_chat_splits_them(text):
    bot_ok, _ = core._validate_server_value("app.client_config.dns1", text)
    parts = [p for p in text.replace(",", " ").split() if p]
    if bot_ok:
        # бот пишет первый адрес в dns1, второй (или тот же) — в dns2
        assert _ranges.parse("app.client_config.dns1", RULES["app.client_config.dns1"], parts[0]) == parts[0]
        second = parts[1] if len(parts) > 1 else parts[0]
        assert _ranges.parse("app.client_config.dns2", RULES["app.client_config.dns2"], second) == second
    elif len(parts) == 1 or not parts:
        assert _raises("app.client_config.dns1", parts[0] if parts else "")


@pytest.mark.parametrize("text", ["admin@example.org", "a@b.c", "admin@example", "a b@example.org", "@example.org",
                                  "admin@", "x" * 250 + "@e.org", " admin@example.org "])
def test_the_mail_address_passes_the_agent_exactly_when_it_passes_the_chat(text):
    key = "email.resume_address"
    raw = text.strip()                                  # ввод бот берёт без пробелов по краям
    if mail.is_address(raw):
        assert _ranges.parse(key, RULES[key], raw) == raw
    else:
        assert _raises(key, raw)


@pytest.mark.parametrize("text", ["50", "0", "10%", "10% 50", "100000", "100001", "101%", "10% 0", "abc", "", "5.5"])
def test_the_bonus_passes_the_agent_exactly_when_it_passes_the_chat(text):
    from awgbot.domain.services.traffic import bonus
    try:
        spec = bonus.parse(text)
    except ValueError:
        spec = None
    conf = _Conf()
    s = Settings(conf=conf, bonus=_Traffic())
    if spec is None:
        with pytest.raises(Exception):
            s.set("limits.traffic_bonus_gb", text)
        return
    s.set("limits.traffic_bonus_gb", str(spec.stored()))
    assert conf.data["limits.traffic_bonus_gb"] == spec.stored()


def _raises(key, text) -> bool:
    try:
        _ranges.parse(key, RULES[key], text)
    except _ranges.Bad:
        return True
    return False


def test_the_answer_type_is_the_contract_type():
    assert Settings(conf=_Conf()).get(["app.routing.enabled"]) == [Value("app.routing.enabled", "absent", "")]
