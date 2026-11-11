"""Конфиги и сверка пиров прежнего слоя — через модули агента, собранные над
его базой.

Агент собирается один раз на экземпляр прежнего слоя, а настройки установки
правятся из чата на ходу: собранный агент обязан читать их при каждой выдаче,
а не на сборке. Порог пропаж и признак гостевого экземпляра — на сборке: в
процессе они не меняются.

Цена ошибки: настройка, «замёрзшая» в собранном агенте, — экран показывает
новый адрес сервера, а выданная через минуту ссылка несёт прежний, и замечает
это только тот, у кого не подключается.
"""
from __future__ import annotations

import pytest

from awgbot.agent.configs.ops import Configs
from awgbot.agent.peers.ops import Peers
from awgbot.common import settings
from awgbot.domain import configgen
from awgbot.domain.services import Services

pytestmark = pytest.mark.integration


def _over(monkeypatch, **values):
    real = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None: values.get(k, real(k, d)))


def test_the_layer_builds_the_agent_on_first_use_and_not_in_the_constructor():
    svc = Services(None)
    assert "agent" not in vars(svc), "агент собран в конструкторе"


def test_the_assembled_agent_carries_configs_and_peers(services):
    agent = services.agent
    assert isinstance(agent.configs, Configs) and isinstance(agent.peers, Peers)
    assert services.agent is agent, "агент собирается один раз на экземпляр"


def test_a_setting_changed_after_assembly_reaches_the_next_config(services, make_active_client, fake_awg,
                                                                  monkeypatch):
    client = make_active_client(name="c", tg_id=7301)
    dev = services.add_device(client.id, "Тел")
    _ = services.agent                                    # агент уже собран
    first = configgen.decode_vpn(services.generate_config(dev.device_id)["vpn"])
    _over(monkeypatch, **{"app.network.server_host": "vpn.example.org", "app.client_config.dns1": "10.8.1.1"})
    second = configgen.decode_vpn(services.generate_config(dev.device_id)["vpn"])
    assert first["hostName"] != "vpn.example.org"
    assert second["hostName"] == "vpn.example.org" and second["dns1"] == "10.8.1.1"


def test_the_new_device_config_and_the_reissued_one_are_the_same(services, make_active_client, fake_awg):
    """Конфиг нового устройства прежний слой собирает сам, перевыпуск — модуль:
    резолвер и сети администратора у них из одного места, и конфиги совпадают."""
    client = make_active_client(name="c", tg_id=7302)
    dev = services.add_device(client.id, "Тел")
    again = services.generate_config(dev.device_id)
    assert (dev.conf, dev.vpn) == (again["conf"], again["vpn"])


def test_the_admin_new_device_config_and_the_reissued_one_are_the_same(services, make_active_client, fake_awg,
                                                                        monkeypatch):
    from awgbot.common import config
    from awgbot.infra import admindns
    monkeypatch.setattr(config, "CLIENT_ALLOWED_IPS", "10.8.1.0/24, 192.168.1.0/24")
    monkeypatch.setattr(admindns, "serving", lambda: True)
    monkeypatch.setattr(admindns, "addr", lambda: "10.255.53.53")
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID, device_limit=0)
    dev = services.add_device(admin.id, "Mac")
    again = services.generate_config(dev.device_id)
    assert "DNS = 10.255.53.53, 10.255.53.53" in dev.conf, "условие: устройство администратора с резолвером"
    assert "10.240.0.0/12" in dev.conf, "условие: сети пространства в AllowedIPs"
    assert (dev.conf, dev.vpn) == (again["conf"], again["vpn"])
