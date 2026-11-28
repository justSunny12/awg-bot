"""build.py — сборка модуля configs.

    configs_lan: Bind[configs_needs.Lan] = Bind("configs.lan")
    configs_generation: Bind[configs_needs.Generation] = Bind("configs.generation")
    configs = configs_build.build(base, devices=devices.api, users=users.api, peers=peers.api,
                                  resolver=resolver.api, lan=configs_lan, generation=configs_generation)
    …
    configs_lan.put(slots_serves.Lan(slots.api))                   # порт `configs.Lan`
    configs_generation.put(migration_serves.Generation(migration.api))   # порт `configs.Generation`

Аргументы (договор сборки сверх общего вида):
- `devices`, `users`, `peers`, `resolver` — договоры нижних (ключи устройства, «профиль
  администратора», параметры интерфейса пира, адреса DNS);
- `lan`, `generation` — места своих портов: берутся при выдаче конфига, не при сборке.

Тактов, событий, стороны хоста и шагов старта нет. Замечание при запуске `no_server_host` (данных нет;
место строки — `NO_SERVER_HOST_RANK`): адрес сервера для пользователей не задан — пустой или ключа нет. Без него
каждый выданный конфиг устройства уходит с пустым адресом сервера и не подключается, а запуск агента он не
останавливает: остальное (учёт, шлюзы, уведомления) работает и без адреса. Проверки владельца настроек
(`Built.setting_checks`): `app.network.server_host` (IP или доменное имя), `app.client_config.
server_name` (не пусто, до 64 знаков). Конфиг устройства в слоте шлюза (`of_gateway`) отдаётся в форме
аплинка шлюза: без строки DNS и с `Table = off`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.configs import hosts
from awgbot.agent.configs.api import Api
from awgbot.agent.configs.needs import Generation, Lan
from awgbot.agent.configs.model import SERVER_HOST, SERVER_NAME
from awgbot.agent.configs.ops import Configs
from awgbot.agent.devices import api as devices_api
from awgbot.agent.kernel.wiring import Base, Bind, Built, Remark
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.users import api as users_api

NAME = "configs"
NO_SERVER_HOST: Final = "no_server_host"
# первым в перечне: без адреса не подключается ни одно устройство с новым конфигом — важнее прочих замечаний
NO_SERVER_HOST_RANK: Final = 5


def build(base: Base, *, devices: devices_api.Api, users: users_api.Api, peers: peers_api.Ifaces,
          resolver: resolver_api.Api, lan: Bind[Lan], generation: Bind[Generation]) -> Built[Api]:
    ops = Configs(conf=base.conf, devices=devices, users=users, peers=peers, resolver=resolver, lan=lan,
                  generation=generation)

    def remarks() -> tuple[Remark, ...]:
        return () if ops.server_host() else (Remark(NO_SERVER_HOST, NO_SERVER_HOST_RANK),)

    return Built[Api](NAME, Api, ops, remarks=remarks, setting_checks={SERVER_HOST.key: hosts.server_host_check,
                                                      SERVER_NAME.key: hosts.server_name_check})


__all__ = ["NAME", "NO_SERVER_HOST", "NO_SERVER_HOST_RANK", "build"]
