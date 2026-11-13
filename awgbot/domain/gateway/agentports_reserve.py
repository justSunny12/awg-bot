"""
agentports_reserve.py — порты стороны резерва на шлюзе (`agent/gw/reserve`) над прежним слоем.

Сторона хоста — фасады прежнего слоя: скрипт линка к резерву (`infra/gwguard/rsv`),
зонды кворума (`infra/quoprobe`), обвязка шлюза (`infra/gwguard`), запись у
авторитетного сервера (`util/dnsapi`), разрешение имени (`util/nets`), файлы
состояния (`util/jsonfile`). Обвязку, зонды и запись тела прежде брали в момент
вызова — порт берёт их так же (`_wire.Late`): подмена модуля целиком доходит до
тела. Диапазоны Telegram — значение на момент сборки.

Сосед — обход Telegram через линк к резерву: его тело ещё исполняется на объекте
сервисов, порт — сам объект; такт берётся у него при каждом вызове, подмена на
экземпляре доходит.
"""
from __future__ import annotations

from awgbot.agent.gw.reserve._ports import Ports
from awgbot.domain.services.reserve._wire import Late
from awgbot.infra.gwguard import rsv
from awgbot.infra.nftguard.common import TG_OUT4
from awgbot.util import jsonfile, nets


def ports(services) -> Ports:
    return Ports(link=rsv, probes=Late("awgbot.infra", "quoprobe"), guard=Late("awgbot.infra", "gwguard"),
                 dns=Late("awgbot.util", "dnsapi"), names=nets, files=jsonfile, tg_nets=TG_OUT4, tgvia=services)
