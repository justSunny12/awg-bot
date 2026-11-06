"""Окружение скрипта линка из строки слота в базе (`_slot_env`): только
значения по форме.

Строку слота правит не только свой код: её приносят реплика и журнал резерва
от второй стороны пары. Скрипт линка работает от root и пишет имя, порт и
адреса /30 в конфиги AWG обеих сторон. Цена ошибки: подсеть
`10.99.99.0/30\\nPreUp = <команда> #.0/30` — строка `PreUp` в конфиге линка
ВПС, и `awg-quick up` исполняет её от root при следующей смене ключей,
подключении или переустановке слота.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from awgbot.common import config
from awgbot.domain.services import ServiceError

pytestmark = pytest.mark.integration


def _gw(**over):
    vals = {"link_if": "awglink", "link_port": 443, "link_cidr": "10.99.99.0/30"}
    vals.update(over)
    return SimpleNamespace(**vals)


@pytest.mark.parametrize("over", [
    {"link_cidr": "10.99.99.0/30\nPreUp = touch /nonexistent-awgtst #.0/30"},
    {"link_cidr": "10.99.99.1/30"},                     # биты хоста
    {"link_cidr": "10.99.99.0"},                        # не сеть, адрес — /32 молча
    {"link_cidr": "x[$(id)]"},
    {"link_cidr": ""},
    {"link_cidr": "fd00::/126"},
    {"link_if": "awglink\nPostUp = id"},
    {"link_if": "-awglink"},
    {"link_if": "a" * 16},
    {"link_if": ""},
    {"link_port": "443\nPostUp = id"},
    {"link_port": 0},
    {"link_port": 70000},
    {"link_port": None},
], ids=["cidr-newline", "cidr-host-bits", "cidr-bare", "cidr-subst", "cidr-empty", "cidr-v6",
        "if-newline", "if-dash", "if-long", "if-empty", "port-newline", "port-0", "port-big", "port-none"])
def test_a_slot_out_of_shape_gives_no_environment(services, over):
    with pytest.raises(ServiceError, match="не по форме"):
        services._slot_env(_gw(**over))


def test_a_good_slot_gives_the_same_environment_as_before(services, monkeypatch):
    monkeypatch.setattr(config, "SERVER_HOST", "")
    env = services._slot_env(_gw(link_if="awglink2", link_port="8443", link_cidr="10.99.99.4/30"))
    assert {k: env[k] for k in ("LINK_IF", "LINK_PORT", "LINK_CIDR")} == \
        {"LINK_IF": "awglink2", "LINK_PORT": "8443", "LINK_CIDR": "10.99.99.4/30"}, env


def test_adopting_links_skips_a_tampered_slot_and_takes_the_good_one(services, make_active_client, monkeypatch,
                                                                      tmp_path, caplog):
    """Принятие линков на старте: у слота 2 подсеть в базе с переводом строки
    (её принесла реплика) — скрипт линка для него не запускается, строка в
    журнал; слот 1 принимается как обычно."""
    cl = make_active_client(name="Шлюзы", tg_id=7001)
    d1 = services.add_device(cl.id, "GW1").device_id
    d2 = services.add_device(cl.id, "GW2").device_id
    services.db.gateway_add(d1, "awglink", 443, "10.99.99.0/30", slot_id=1)
    services.db.gateway_add(d2, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    with services.db._tx() as cur:
        cur.execute("UPDATE gateways SET link_cidr = ? WHERE id = 2",
                    ("10.99.99.4/30\nPreUp = touch /nonexistent-awgtst #.4/30",))
    awg_dir = tmp_path / "awg"; awg_dir.mkdir()
    for name in ("awglink", "awglink2"):
        (awg_dir / f"{name}.conf").write_text("[Interface]\n", encoding="utf-8")
    monkeypatch.setattr(config, "AWG_DIR", str(awg_dir))
    monkeypatch.setattr(type(services), "_SYS_NET", str(tmp_path / "net"))
    runs = []
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env: runs.append((mode, dict(env))))
    with caplog.at_level(logging.WARNING):
        done = services.gateway_links_adopt()
    assert done == ["awglink"], done
    assert [(m, e["LINK_IF"], e["LINK_CIDR"]) for m, e in runs] == [("--adopt", "awglink", "10.99.99.0/30")], runs
    assert not any("PreUp" in str(e) for _, e in runs), "подсеть с переводом строки дошла до скрипта"
    assert any("awglink2" in r.getMessage() and "не по форме" in r.getMessage() for r in caplog.records), \
        [r.getMessage() for r in caplog.records]
