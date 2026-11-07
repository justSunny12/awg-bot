"""
Юнит обвязки шлюза: строки Environment=, которые агент пишет по документу
конфигурации (`unit_set_env`, `unit_restore`) — через core (`unit.env_put`);
юнит — файл подставного хоста core, `daemon-reload` — его ответ.

Цена ошибки: правка чужой строки стирает ключ, по которому скрипт узнаёт своё
устройство.
"""
from __future__ import annotations

import pytest

from awgbot.infra import gwguard
from tests.unit._gw_unit_common import UNIT_FILE, UNIT_TEXT, _cp, _Unit

pytestmark = pytest.mark.unit


@pytest.fixture()
def unit(tmp_path, monkeypatch):
    u = _Unit(tmp_path, monkeypatch)
    yield u
    assert u.stray == [], f"агент звал systemctl юнита обвязки сам, мимо core: {u.stray}"


# ── правка юнита ─────────────────────────────────────────────────────────────

def test_rewriting_the_unit_touches_only_the_named_lines(unit):
    """Юнит несёт и ключи шлюза, и чужие строки. Правка настроек обязана
    поменять ровно свои строки, а прочее оставить байт в байт — иначе доставка
    подсетей однажды сотрёт ключ, по которому скрипт узнаёт свою машину."""
    before = gwguard.unit_set_env({"LAN_SUBNETS": "192.168.70.0/24 10.20.0.0/16",
                                   "RESOLVER": ""})
    assert before == {"LAN_SUBNETS": "192.168.68.0/24", "RESOLVER": "10.9.1.1"}, \
        f"для отката возвращены не прежние строки: {before!r}"
    after = unit.text()
    assert 'Environment="LAN_SUBNETS=192.168.70.0/24 10.20.0.0/16"' in after
    assert "Environment=RESOLVER=\n" in after                   # строка генератора без кавычек — вид сохранён
    changed = [(a, b) for a, b in zip(UNIT_TEXT.splitlines(), after.splitlines()) if a != b]
    assert len(changed) == 2 and len(after.splitlines()) == len(UNIT_TEXT.splitlines()), changed
    # тот же юнит читает скрипт обвязки и снимок агента — форматы обязаны сойтись
    assert gwguard.unit_env("LAN_SUBNETS") == "192.168.70.0/24 10.20.0.0/16"
    assert gwguard.unit_env("RESOLVER") == ""
    assert gwguard.unit_env("GATEWAY_PUBKEY") == "AAAAPUBKEY="
    assert ["systemctl", "daemon-reload"] in unit.calls, "systemd не перечитал изменённый юнит"


def test_a_unit_rewritten_by_the_channel_stays_readable_only_by_root(unit):
    """Скрипт обвязки ставит юниту 0600. Вернись права к 0644 после первой
    доставки подсетей — любой локальный пользователь шлюза (OMV, шары) читал
    бы юнит, в том числе юнит прежнего выпуска, где ещё лежит конфиг аплинка
    с приватным ключом."""
    unit.put(UNIT_TEXT, mode=0o644)                # юнит прежнего выпуска
    gwguard.unit_set_env({"LAN_SUBNETS": "192.168.70.0/24"})
    assert unit.mode() == 0o600, oct(unit.mode())


def test_admin_addresses_written_by_the_channel_read_back_as_a_list(unit):
    """Файервол шлюза берёт устройства админа из юнита; список из трёх адресов
    обязан прочитаться тремя адресами, а не одним со скобкой."""
    gwguard.unit_set_env({"ADMIN_IPS": "10.8.1.2 10.8.1.3 10.8.1.4"})
    assert gwguard.unit_admin_ips() == ["10.8.1.2", "10.8.1.3", "10.8.1.4"]


def test_an_unquoted_line_keeps_its_form_and_reads_back_the_same(unit):
    """Скрипт пишет часть строк без кавычек (LAN_MODE, RESOLVER), канал —
    новые строки в кавычках. Правка сохраняет вид стоящей строки (откат
    прежними значениями возвращает текст генератора байт в байт), а читатель
    видит одно и то же значение в обоих видах: иначе снимок после доставки
    показал бы расхождение, которого нет."""
    gwguard.unit_set_env({"LAN_MODE": "1", "RESOLVER": "10.9.1.2"})
    assert "Environment=LAN_MODE=1\n" in unit.text() and 'Environment="LAN_MODE' not in unit.text()
    assert gwguard.unit_env("LAN_MODE") == "1" and gwguard.lan_mode() is True
    assert gwguard.unit_env("RESOLVER") == "10.9.1.2"


def test_a_key_missing_from_an_old_unit_is_added_before_the_start_line(unit):
    """Обвязка старого образца — без строки PEER_LAN_NETS. Добавленная строка
    обязана стоять до ExecStart, иначе скрипт её не увидит."""
    unit.put(UNIT_TEXT.replace('Environment="PEER_LAN_NETS="\n', ""))
    before = gwguard.unit_set_env({"PEER_LAN_NETS": "10.30.0.0/24"})
    text = unit.text()
    assert text.index('Environment="PEER_LAN_NETS=10.30.0.0/24"') < text.index("EnvironmentFile=")
    assert gwguard.unit_env("PEER_LAN_NETS") == "10.30.0.0/24"
    assert before == {"PEER_LAN_NETS": None}, f"строки не было — откат обязан её снять, а не оставить пустой: {before}"


def test_a_unit_without_a_start_line_is_left_alone(unit):
    broken = "[Service]\nEnvironment=LAN_MODE=1\n"
    unit.put(broken)
    with pytest.raises(gwguard.GwGuardError):
        gwguard.unit_set_env({"LAN_SUBNETS": "192.168.70.0/24"})
    assert unit.text() == broken and unit.calls == [] and unit.writes() == []


def test_without_the_unit_the_rewrite_is_refused_and_nothing_appears(unit):
    """Обвязку откатили (--rollback) — юнита нет: правка — отказ, а не новый
    юнит из одних строк окружения."""
    unit.remove()
    with pytest.raises(gwguard.GwGuardError, match="absent"):
        gwguard.unit_set_env({"LAN_SUBNETS": "192.168.70.0/24"})
    assert UNIT_FILE not in unit.host.files and unit.calls == []


def test_the_unit_writer_refuses_quotes_and_newlines_on_its_own(unit):
    """Вторая линия обороны: даже если проверку сообщения когда-нибудь ослабят,
    запись в юнит сама не пропустит кавычку и перевод строки."""
    for bad in ('192.168.1.0/24"\nExecStart=/bin/sh', "1;reboot", "a"):
        with pytest.raises(gwguard.GwGuardError):
            gwguard.unit_set_env({"LAN_SUBNETS": bad})
    assert unit.text() == UNIT_TEXT and unit.calls == [] and unit.core.calls == [], \
        "значение не по форме дошло до core"


def test_restoring_the_unit_brings_back_the_text_byte_for_byte(unit):
    """Откат правки прежними строками возвращает юнит байт в байт (строки,
    которые канал уже писал в кавычках) — и systemd перечитывает его снова."""
    before = gwguard.unit_set_env({"LAN_SUBNETS": "192.168.70.0/24"})
    gwguard.unit_restore(before)
    assert unit.text() == UNIT_TEXT
    assert unit.calls.count(["systemctl", "daemon-reload"]) == 2


def test_a_refused_reload_puts_the_previous_text_back(unit):
    """daemon-reload отказал — юнит возвращается прежним текстом байт в байт:
    «не применилось» при новых значениях на диске — худший исход, следующая
    доставка увидела бы «совпало» и ничего бы не перезапустила."""
    unit.reload = [_cp(1, err=b"Access denied"), _cp(0)]
    with pytest.raises(gwguard.GwGuardError, match="Access denied"):
        gwguard.unit_set_env({"LAN_SUBNETS": "192.168.70.0/24"})
    assert unit.text() == UNIT_TEXT
    assert len(unit.writes()) == 2 and unit.writes()[-1] == UNIT_TEXT.encode(), "прежний текст не возвращён"
    assert gwguard.unit_set_env({"LAN_SUBNETS": "192.168.70.0/24"}) == {"LAN_SUBNETS": "192.168.68.0/24"}, \
        "после отказа и возврата следующая правка не видит прежних строк"
