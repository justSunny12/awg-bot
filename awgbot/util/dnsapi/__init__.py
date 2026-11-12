"""Прежний путь провайдеров записи DNS — тот же пакет, что `awgbot/agent/reserve/record/dnsapi/`,
а не копия: `awgbot.util.dnsapi` и каждая его часть (`awgbot.util.dnsapi.common`, `.duckdns` …)
отдают те же объекты модулей. На этом держится сеть тестов и стенда: подмена чтения записи по
прежнему пути (`dnsapi.read_authoritative`, `dnsapi.provider_for`, `common.net4.urlopen`,
`dyndns2.http`) доходит до тела.

Части здесь не лежат: имена частей — те же модули агента, записанные под прежними именами
до того, как прежний пакет сам станет пакетом агента (иначе импорт части по прежнему пути
нашёл бы файл в каталоге агента и собрал бы из него второй модуль).

Здесь же — то, чего частям агента импортировать нельзя: сеть «только IPv4» (`net4`) и
разрешение имени с потолком ожидания (`nets`) — модулями целиком.
"""
from __future__ import annotations

import sys

from awgbot.util import net4, nets

from awgbot.agent.reserve.record import dnsapi as _same
from awgbot.agent.reserve.record.dnsapi import cloudflare, common, digitalplat, duckdns, dyndns2, manual

# части прежнего пакета — по порядку файлов прежнего каталога
PARTS = (cloudflare, common, digitalplat, duckdns, dyndns2, manual)

common.net4 = net4
common.nets = nets

for _part in PARTS:
    sys.modules[f"{__name__}.{_part.__name__.rsplit('.', 1)[1]}"] = _part
sys.modules[__name__] = _same
