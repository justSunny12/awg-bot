"""Модуль настроек агента (awgbot/agent/settings): чтение словом и видом, запись по таблице допустимого.

- чтение отдаёт значение как оно лежит в файле, без умолчаний: ключа нет — `absent`, пустое —
  `null`; тумблер, число, слово, список и раздел — своим видом; порядок — как в запросе; ключ не
  «<файл>.<путь>» — `invalid{why: key}`;
- запись: тумблер — только «true»/«false»; число — пределы или ряд таблицы (`range` с пределами,
  `choice`); слово — ряд или форма (домен, имя сервера, адрес резолвера, адрес почты); добавка при
  исчерпании — правилом модуля трафика, в файл — в прежней форме (число или «N%», «N% M»);
- ключа нет в таблице — только тумблер и только поверх тумблера или пустого места (кнопка прежних
  выпусков не перепишет строку, число или раздел);
- файл не разбирается на запись — `failed{why: unwritable}` со словами хранилища, ничего не записано.

Цена ошибки: агент, принявший то, что ввод в чате не пускал, записал бы в ссылки пользователей
сломанный домен или порог в секундах вместо минут; отказ без слов хранилища оставил бы человека без
причины, почему кнопка не сработала.
"""
from __future__ import annotations

import datetime as dt

import pytest

from awgbot.agent.settings import model as m
from awgbot.agent.settings.files import Unwritable
from awgbot.agent.settings.ops import Settings
from awgbot.agent.traffic.model import Bonus
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit


class _Conf:
    """Файлы настроек в памяти; `broken` — запись отказывает словами хранилища."""

    def __init__(self, **data):
        self.data = {k.replace("__", "."): v for k, v in data.items()}
        self.broken = ""
        self.writes: list[tuple[str, object]] = []

    def read(self, key):
        return (key in self.data, self.data.get(key))

    def write(self, key, value):
        if self.broken:
            raise Unwritable(self.broken)
        self.writes.append((key, value))
        self.data[key] = value


class _Traffic:
    """Разбор добавки — как у модуля трафика: «N», «N%», «N% M», «0»; иное — отказ."""

    def bonus_parse(self, text):
        from awgbot.agent.traffic import _bonus
        try:
            return _bonus.parse(text)
        except ValueError:
            raise ApiError("failed", {"why": "bonus"}) from None


def _refusal(call):
    with pytest.raises(ApiError) as e:
        call()
    return e.value.name, e.value.data.get("why"), e.value.data


# ── чтение ──────────────────────────────────────────────────────────────────

def test_get_gives_each_value_by_its_kind_in_the_order_asked():
    conf = _Conf()
    conf.data.update({"a.flag": True, "a.n": 7, "a.f": 0.5, "a.s": "vpn.example.org", "a.none": None,
                      "a.list": ["203.0.113.7", "home.example.org"], "a.sec": {"dns1": "192.0.2.1"},
                      "a.day": dt.date(2026, 1, 2)})
    keys = ["a.sec", "a.flag", "a.missing", "a.n", "a.f", "a.s", "a.none", "a.list", "a.day"]
    got = Settings(conf=conf).get(keys)
    assert [v.key for v in got] == keys
    assert [(v.kind, v.text) for v in got] == [
        ("json", '{"dns1": "192.0.2.1"}'), ("bool", "true"), ("absent", ""), ("int", "7"), ("float", "0.5"),
        ("str", "vpn.example.org"), ("null", ""), ("json", '["203.0.113.7", "home.example.org"]'),
        ("str", "2026-01-02")]


@pytest.mark.parametrize("bad", ["", "app", ".app", "app.", "app..x", "app x.y", "app.x/y"])
def test_get_refuses_a_key_that_is_not_file_and_path(bad):
    assert _refusal(lambda: Settings(conf=_Conf()).get(["app.ok", bad]))[:2] == ("invalid", m.KEY)


def test_get_reads_the_store_every_time():
    conf = _Conf(app__n=1)
    s = Settings(conf=conf)
    assert s.get(["app.n"])[0].text == "1"
    conf.data["app.n"] = 2                         # правка руками, подхваченная кэшем файлов
    assert s.get(["app.n"])[0].text == "2"


# ── запись по таблице ───────────────────────────────────────────────────────

def test_a_toggle_takes_only_true_or_false():
    conf = _Conf()
    s = Settings(conf=conf)
    assert s.set("quiet_hours.quiet_hours_enabled", "false") == m.Value("quiet_hours.quiet_hours_enabled", "bool",
                                                                         "false")
    assert conf.data["quiet_hours.quiet_hours_enabled"] is False
    for word in ("on", "1", "True", ""):
        assert _refusal(lambda: s.set("quiet_hours.quiet_hours_enabled", word))[:2] == ("invalid", m.FORMAT)
    assert conf.writes == [("quiet_hours.quiet_hours_enabled", False)]


@pytest.mark.parametrize("key, lo, hi", [
    ("quiet_hours.quiet_hours_start", 0, 23), ("resource_alerts.thresholds_percent.cpu", 1, 100),
    ("app.gateway.temp_alert_c", 40, 100), ("app.scheduler.monitor_minutes", 1, 1440),
    ("app.gateway.handshake_max_age", 60, 86400), ("email.poll_interval_sec", 60, 3600),
    ("app.scheduler.backup_day", 1, 28), ("pause.monthly_pause_days", 0, 31), ("app.client_config.mtu", 1280, 1500),
])
def test_a_number_outside_its_bounds_is_refused_with_the_bounds(key, lo, hi):
    conf = _Conf()
    s = Settings(conf=conf)
    for inside in (lo, hi):
        assert s.set(key, str(inside)).text == str(inside) and conf.data[key] == inside
    for outside in (lo - 1, hi + 1):
        why = _refusal(lambda: s.set(key, str(outside)))
        assert why[:2] == ("invalid", m.RANGE) and (why[2]["lo"], why[2]["hi"]) == (lo, hi)
    assert _refusal(lambda: s.set(key, "пять"))[:2] == ("invalid", m.FORMAT)
    assert conf.writes == [(key, lo), (key, hi)]


@pytest.mark.parametrize("key, good, bad", [
    ("app.routing.probe_seconds", "45", "40"), ("app.routing.lists_refresh_hours", "3", "5"),
    ("app.scheduler.backup_channel", "email", "mail"), ("updates.poll_schedule", "week", "never"),
    ("reserve.return", "button", "later"),
])
def test_a_value_outside_its_row_is_refused(key, good, bad):
    conf = _Conf()
    s = Settings(conf=conf)
    s.set(key, good)
    assert str(conf.data[key]) == good and type(conf.data[key]) is (int if good.isdigit() else str)
    why = _refusal(lambda: s.set(key, bad))
    assert why[:2] == ("invalid", m.CHOICE) and why[2]["choices"]


@pytest.mark.parametrize("key, text, why", [
    ("app.network.server_host", "203.0.113.10", None), ("app.network.server_host", "vpn.example.org", None),
    ("app.network.server_host", "не адрес", m.HOST), ("app.network.server_host", "", m.EMPTY),
    ("app.network.server_host", "10.8.1.300", m.IP_TYPO),
    ("app.client_config.server_name", "x" * 64, None), ("app.client_config.server_name", "x" * 65, m.LONG),
    ("app.client_config.server_name", "", m.EMPTY),
    ("app.client_config.dns1", "192.0.2.1", None), ("app.client_config.dns1", "fd00::1", None),
    ("app.client_config.dns1", "fe80::1%eth0", m.ADDRESS), ("app.client_config.dns1", "", m.EMPTY),
    ("app.client_config.dns1", "192.0.2.1, 192.0.2.2", m.ADDRESS),
    ("app.client_config.dns2", "", None), ("app.client_config.dns2", "резолвер", m.ADDRESS),
    ("email.resume_address", "", None), ("email.resume_address", "admin@example.org", None),
    ("email.resume_address", "admin@example", m.ADDRESS), ("email.resume_address", "a b@example.org", m.ADDRESS),
])
def test_words_are_checked_by_their_form(key, text, why):
    conf = _Conf()
    s = Settings(conf=conf)
    if why is None:
        assert s.set(key, text) == m.Value(key, "str", text) and conf.data[key] == text
    else:
        assert _refusal(lambda: s.set(key, text))[:2] == ("invalid", why)
        assert conf.writes == []


@pytest.mark.parametrize("text, stored", [("50", 50), ("0", 0), ("10%", "10%"), ("10% 50", "10% 50")])
def test_the_bonus_is_parsed_by_the_traffic_rule_and_stored_in_the_prior_form(text, stored):
    conf = _Conf()
    Settings(conf=conf, bonus=_Traffic()).set("limits.traffic_bonus_gb", text)
    assert conf.data["limits.traffic_bonus_gb"] == stored and type(conf.data["limits.traffic_bonus_gb"]) is type(stored)


def test_a_bonus_the_traffic_rule_refuses_and_a_build_without_traffic_are_refused():
    conf = _Conf()
    assert _refusal(lambda: Settings(conf=conf, bonus=_Traffic()).set("limits.traffic_bonus_gb", "200%"))[:2] == \
        ("invalid", m.FORMAT)
    assert _refusal(lambda: Settings(conf=conf).set("limits.traffic_bonus_gb", "50"))[:2] == ("invalid", m.KEY)
    assert conf.writes == []


def test_the_answer_is_the_value_read_back_after_the_write():
    class _Rounding(_Conf):
        def write(self, key, value):
            super().write(key, value)
            self.data[key] = 99                       # реакция на изменение поправила значение сама
    assert Settings(conf=_Rounding()).set("app.monitoring.alert_streak", "5") == \
        m.Value("app.monitoring.alert_streak", "int", "99")


# ── ключ вне таблицы ────────────────────────────────────────────────────────

@pytest.mark.parametrize("held", [None, True, False, "on", "1", "off", "no", ""], ids=repr)
def test_an_unlisted_key_takes_a_toggle_over_a_toggle_or_nothing(held):
    conf = _Conf()
    if held is not None:
        conf.data["notifications.quiet_hours"] = held
    Settings(conf=conf).set("notifications.quiet_hours", "true")
    assert conf.data["notifications.quiet_hours"] is True


@pytest.mark.parametrize("held", ["vpn.example.org", 443, {"dns1": "192.0.2.1"}, ["203.0.113.7"]], ids=repr)
def test_an_unlisted_key_does_not_overwrite_what_is_not_a_toggle(held):
    conf = _Conf()
    conf.data["app.network.server_port"] = held
    assert _refusal(lambda: Settings(conf=conf).set("app.network.server_port", "true"))[:2] == \
        ("invalid", m.NOT_TOGGLE)
    assert conf.writes == [] and conf.data["app.network.server_port"] == held


def test_an_unlisted_key_takes_nothing_but_a_toggle():
    conf = _Conf()
    assert _refusal(lambda: Settings(conf=conf).set("app.awg.conf_dir", "/tmp"))[:2] == ("invalid", m.FORMAT)
    assert _refusal(lambda: Settings(conf=conf).set("app", "true"))[:2] == ("invalid", m.KEY)
    assert conf.writes == []


# ── отказ файла ─────────────────────────────────────────────────────────────

def test_an_unwritable_file_is_a_failure_with_the_words_of_the_store():
    conf = _Conf(app__monitoring__alert_streak=5)
    conf.broken = "DUMMY: conf/app.yaml не разбирается"
    name, why, data = _refusal(lambda: Settings(conf=conf).set("app.monitoring.alert_streak", "7"))
    assert (name, why, data["detail"]) == ("failed", m.UNWRITABLE, conf.broken)
    assert conf.data["app.monitoring.alert_streak"] == 5


def test_the_bonus_port_sees_the_text_as_sent():
    seen = []

    class _Spy:
        def bonus_parse(self, text):
            seen.append(text)
            return Bonus("pct_cap", pct=10, cap=50)
    Settings(conf=_Conf(), bonus=_Spy()).set("limits.traffic_bonus_gb", "10% 50")
    assert seen == ["10% 50"]
