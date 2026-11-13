"""install/reserve-pair-setup.sh --set-endpoint — адрес второй стороны в живой конфиг линка пары.

Скрипт гоняется целиком под sh с подставными командами и журналом (обвязка —
tests/unit/test_reserve_pair_script.py). Режим зовёт правило агента, когда ядро
уже видит вторую сторону с нового адреса: конфиг переписывается с новой строкой
`Endpoint`, всё остальное (ключи, PSK, обфускация, порт, keepalive, штамп) — из
живого конфига как было, интерфейс не трогается.

Цена ошибки: переподнятый линк рвёт канал пары на каждой записи; потерянный PSK
или ключ — линк на ключах, которых нет у второй стороны; потерянный штамп до кода —
карантин снят раньше времени; запись во время смены ключей — коммит `.next` вернул
бы прежний адрес; перевод строки в адресе — строка `PostUp` в конфиге root.
"""
from __future__ import annotations

import pytest

from tests.unit.test_reserve_pair_script import OBF, PID, _Host, _k, _kv

pytestmark = pytest.mark.unit

NEW = "203.0.113.7:47101"


@pytest.fixture()
def host(tmp_path):
    return _Host(tmp_path)


def _join(host, **over):
    env = {"PAIR_ID": PID, "PAIR_PRIV": _k("ACCPRIV"), "PAIR_PEER_PUB": _k("INVPUB"),
           "PAIR_ENDPOINT": "198.51.100.4:47101", **OBF}
    env.update(over)
    r = host.run("--join", **env)
    assert r.returncode == 0, r.stdout + r.stderr


def _paired(host) -> str:
    """Принявший после кода: ключи с PSK, без штампа; живой конфиг — текстом."""
    _join(host)
    r = host.run("--set-peer", PAIR_PRIV=_k("ACCNEW"), PAIR_PEER_PUB=_k("INVNEW"), PAIR_PSK=_k("PSK"), **OBF)
    assert r.returncode == 0, r.stdout + r.stderr
    return host.text()


def _link_calls(host) -> list[str]:
    return [c for c in host.calls() if c.startswith(("awg-quick", "ip ", "awg ", "systemctl"))]


def test_set_endpoint_rewrites_only_the_endpoint_line_and_leaves_the_link_alone(host):
    before = _paired(host)
    r = host.run("--set-endpoint", PAIR_ENDPOINT=NEW, PAIR_PORT="1")
    assert r.returncode == 0 and r.stdout.strip().endswith("endpoint: set"), r.stdout + r.stderr
    after = host.text()
    assert _kv(after)["Endpoint"] == NEW
    want = before.replace("Endpoint = 198.51.100.4:47101", f"Endpoint = {NEW}")
    assert after == want, "кроме строки Endpoint в конфиге что-то сменилось"
    assert _link_calls(host) == [], f"режим тронул интерфейс: {_link_calls(host)}"
    assert host.up.exists(), "линк опущен"
    assert not host.p(".prev").exists() and not host.p(".ep").exists()
    assert host.conf.stat().st_mode & 0o777 == 0o600


def test_set_endpoint_writes_the_line_into_a_config_that_had_none(host):
    """Пригласивший: в его конфиге адреса второй стороны нет с сопряжения."""
    r = host.run("--stage", PAIR_ID=PID)
    assert r.returncode == 0, r.stdout
    before = host.text()
    assert "Endpoint" not in before
    r = host.run("--set-endpoint", PAIR_ENDPOINT=NEW)
    assert r.returncode == 0, r.stdout + r.stderr
    after = host.text()
    assert after == before.replace("PersistentKeepalive", f"Endpoint = {NEW}\nPersistentKeepalive")
    assert _link_calls(host) == []


def test_set_endpoint_keeps_the_stamp_of_the_invitation(host):
    _join(host)
    r = host.run("--set-endpoint", PAIR_ENDPOINT=NEW)
    assert r.returncode == 0, r.stdout
    assert f"# awg-bot: пара {PID}" in host.text(), "штамп карантина пропал до кода"


def test_set_endpoint_keeps_the_listen_port_and_keepalive_of_the_config(host):
    _join(host, PAIR_KEEPALIVE="20-40")
    r = host.run("--set-endpoint", PAIR_ENDPOINT=NEW, PAIR_PORT="51999", PAIR_KEEPALIVE="25")
    assert r.returncode == 0, r.stdout
    conf = _kv(host.text())
    assert (conf["ListenPort"], conf["PersistentKeepalive"]) == ("47101", "20-40")


def test_set_endpoint_refuses_while_the_keys_change_and_touches_nothing(host):
    before = _paired(host)
    assert host.run("--rekey-stage").returncode == 0
    staged = host.text(".next")
    r = host.run("--set-endpoint", PAIR_ENDPOINT=NEW)
    assert r.returncode == 1 and "ОШИБКА" in r.stdout and "смена ключей" in r.stdout, r.stdout
    assert host.text() == before and host.text(".next") == staged
    assert _link_calls(host) == []


@pytest.mark.parametrize("value", [f"{NEW}\nPostUp = touch /tmp/awg-pair-injected", "198.51.100.4:47101;id",
                                   "198.51.100.4 47101", ""])
def test_set_endpoint_refuses_an_address_of_the_wrong_shape_before_writing(host, value):
    before = _paired(host)
    r = host.run("--set-endpoint", PAIR_ENDPOINT=value)
    assert r.returncode == 1 and "ОШИБКА" in r.stdout, r.stdout + r.stderr
    assert host.text() == before and "PostUp" not in host.text()
    assert not host.p(".ep").exists()


def test_set_endpoint_without_a_config_refuses(host):
    r = host.run("--set-endpoint", PAIR_ENDPOINT=NEW)
    assert r.returncode == 1 and "ОШИБКА" in r.stdout
    assert not host.conf.exists()


def test_set_endpoint_refuses_a_config_whose_values_would_not_survive(host):
    """Конфиг, из которого не прочесть ключ, переписан не будет: отказ до записи."""
    _paired(host)
    broken = host.text().replace(f"PublicKey = {_k('INVNEW')}", "PublicKey = короткий")
    host.conf.write_text(broken, encoding="utf-8")
    r = host.run("--set-endpoint", PAIR_ENDPOINT=NEW)
    assert r.returncode == 1 and "не того вида" in r.stdout, r.stdout
    assert host.text() == broken
