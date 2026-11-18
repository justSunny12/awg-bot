"""Чтения модуля настроек: `get` (как лежит в файле), `rules` (что допустимо), `zone` (пояс показа).

Цена ошибки: экран настроек показывает умолчание как записанное и человек не видит, что ключа в файле
нет; секрет утекает на экран; приглашение к вводу врёт о пределах и единице (бот повторял пределы у
себя в девяти файлах — и расходился); моменты в чате рисуются не в том поясе; опечатка пояса в файле
роняет показ времени.
"""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram import model as telegram_model
from awgbot.agent.settings import model as settings_model
from awgbot.proto.errors import ApiError

from . import _make

MON = settings_model.MONITOR_MINUTES
TZ = settings_model.TIMEZONE


# ── get ──────────────────────────────────────────────────────────────────────

def test_get_answers_in_the_order_asked_and_as_the_values_lie_in_the_files(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5, _make.FLAG: True, _make.MODE: "slow",
                                        telegram_model.POOL_ASNS: [62041, 62014]})
    got = st.api.get([_make.MODE.key, MON.key, _make.FLAG.key, telegram_model.POOL_ASNS.key, _make.STEP.key])
    assert [v.key for v in got] == [_make.MODE.key, MON.key, _make.FLAG.key, telegram_model.POOL_ASNS.key,
                                    _make.STEP.key], "ответ не в порядке запроса"
    kinds = [(v.kind, v.text) for v in got]
    assert kinds[:3] == [("str", "slow"), ("int", "5"), ("bool", "true")]
    assert kinds[3][0] == "json" and kinds[3][1].replace(" ", "") == "[62041,62014]"
    assert kinds[4] == ("absent", ""), "ключа в файле нет, а экран получил умолчание как записанное"


def test_get_of_an_empty_value_is_null_and_not_absent(tmp_path):
    st = _make.stand(tmp_path, values={_make.PEER: None})
    (v,) = st.api.get([_make.PEER.key])
    assert v.kind == "null", "пустое значение в файле неотличимо от отсутствующего ключа"


def test_get_of_a_secret_gives_its_kind_without_the_value(tmp_path):
    st = _make.stand(tmp_path)
    (v,) = st.api.get([_make.TOKEN.key])
    assert (v.kind, v.text) == ("secret", ""), "секрет показан через настройки"


def test_get_of_a_key_not_of_the_dotted_form_is_refused(tmp_path):
    st = _make.stand(tmp_path)
    with pytest.raises(ApiError) as e:
        st.api.get(["monitor"])
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "key")


def test_get_writes_nothing(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5000})
    before = {p.name: p.read_text(encoding="utf-8") for p in (st.root / "agent").iterdir()}
    st.api.get([MON.key, _make.STEP.key])
    assert {p.name: p.read_text(encoding="utf-8") for p in (st.root / "agent").iterdir()} == before
    assert st.changed == [] and st.events.signals() == []


# ── rules ────────────────────────────────────────────────────────────────────

def test_rules_give_the_declaration_with_default_scale_and_unit(tmp_path):
    st = _make.stand(tmp_path)
    mon, ratio, mode, cold = st.api.rules([MON.key, _make.RATIO.key, _make.MODE.key, _make.COLD.key])
    assert (mon.kind, mon.lo, mon.hi, mon.unit, mon.default, mon.writable, mon.restart) == \
        ("int", 1, 1440, "min", "3", True, False), f"правило ключа не по объявлению: {mon}"
    assert (ratio.scale, ratio.unit, ratio.default) == (10, "pct", "5")
    assert set(mode.choices) == {"fast", "slow"} and mode.default == "fast"
    assert cold.restart is True, "ключ без hot не помечен «после перезапуска»"


def test_rules_of_a_key_without_screen_are_not_writable(tmp_path):
    st = _make.stand(tmp_path)
    (count,) = st.api.rules([_make.COUNT.key])
    assert count.writable is False


def test_rules_of_an_undeclared_key_say_none_and_not_writable(tmp_path):
    st = _make.stand(tmp_path)
    (info,) = st.api.rules(["app.health.nosuch"])
    assert (info.kind, info.writable) == ("none", False), "необъявленный ключ показан записываемым"


def test_rules_give_the_form_and_the_length_limit(tmp_path):
    st = _make.stand(tmp_path)
    peer, label = st.api.rules([_make.PEER.key, _make.LABEL.key])
    assert peer.form == "ip_or_empty" and label.max == 8


# ── zone ─────────────────────────────────────────────────────────────────────

def test_without_the_key_the_zone_is_the_host_one(tmp_path):
    st = _make.stand(tmp_path)
    z = st.api.zone()
    assert z.source == "host" and z.name == z.host and z.bad == ""


@pytest.mark.parametrize("tz", ["Asia/Yekaterinburg", "Etc/GMT-5"])
def test_a_written_zone_is_in_force(tmp_path, tz):
    st = _make.stand(tmp_path, values={TZ: tz})
    z = st.api.zone()
    assert (z.name, z.source) == (tz, "conf"), "пояс из настроек не действует"


@pytest.mark.parametrize("tz", ["Mars/Olympus", "UTC+5"])
def test_a_zone_that_does_not_parse_falls_back_to_the_host_and_says_what_is_written(tmp_path, tz):
    """Ключ `timezone` — имя базы поясов; «UTC+5» — подпись смещения на экране, а не имя (как в 4.2)."""
    st = _make.stand(tmp_path, values={TZ: tz})
    z = st.api.zone()
    assert (z.source, z.bad) == ("conf_bad", tz), "неразобранный пояс не назван"
    assert z.name == z.host, "при неразобранном поясе действует не пояс хоста"


def test_the_process_zone_of_letters_and_schedules_is_the_zone_of_the_settings(tmp_path):
    """Ядро настроек (`Conf.tz`) — планировщику и письмам — берёт пояс у модуля настроек."""
    st = _make.stand(tmp_path, values={TZ: "Asia/Yekaterinburg"})
    assert st.files.tz() == st.api.zone().name == "Asia/Yekaterinburg", \
        "планировщик и письма живут в другом поясе, чем экраны"


def test_a_zone_without_a_name_is_labelled_by_its_offset_at_the_moment_of_the_build_clock(tmp_path, monkeypatch):
    """Подпись пояса без имени — смещение «сейчас» по часам сборки, а не по настоящим: летом и зимой разное."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from awgbot.agent.settings.ops import offset_label
    from awgbot.common import clock as zones

    berlin = ZoneInfo("Europe/Berlin")
    monkeypatch.setattr(zones, "host_zone", lambda **kw: (berlin, ""))
    labels: dict[str, str] = {}
    for season, days in (("winter", 0), ("summer", 181)):
        (tmp_path / season).mkdir()
        st = _make.stand(tmp_path / season, load=False)
        st.clock.shift(days=days)
        labels[season] = st.api.zone().name
    winter, summer = datetime(2026, 1, 15, 12, tzinfo=berlin), datetime(2026, 7, 15, 12, tzinfo=berlin)
    assert labels == {"winter": offset_label(berlin, winter), "summer": offset_label(berlin, summer)}, \
        "подпись пояса взята не по часам сборки"
    assert labels["winter"] != labels["summer"]
