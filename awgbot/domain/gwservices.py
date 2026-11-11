"""
gwservices.py — сервисы соседних сетей: сборка файла dnsmasq получателя.

Формат записи, разбор вывода avahi и чистка переехали в
`awgbot/common/gwchan/gwservices.py` (формат и чистка обязаны совпадать на
концах канала, а новым частям `domain` недоступен); здесь те же объекты под
прежними именами. Здесь остаются имя файла получателя (у фасада обвязки шлюза)
и сравнение версий (у обновлений), а также сборка файла dnsmasq — единственная
точка, где данные с чужой машины превращаются в конфиг: тесты подменяют её на
этом модуле, и подмена должна доходить до вызывающих.
"""
from __future__ import annotations

from awgbot.common import smbdns
from awgbot.common.gwchan.gwservices import (BROWSE_DOMAIN, LINE_RES, MAX_OWN, MAX_PEER,  # noqa: F401
                                             SERVICE_TYPES, clean, clean_host, clean_name, feed_hash,
                                             ip_in_nets, lines_ok, parse_avahi, reverse_zone)
from awgbot.common.gwchan.gwservices import (_HOST_RE, _HOST_STRIP_RE, _NAME_RE,  # noqa: F401
                                             _NAME_STRIP_RE, _unescape)
from awgbot.util import nets as nets_util
from awgbot.infra import updates as _updates
from awgbot.infra import gwguard

CONF_NAME = gwguard.PEER_SERVICES_CONF_NAME       # файл в /etc/dnsmasq.d на получателе

version_at_least = _updates.version_at_least     # сравнение версий живёт у обновлений


def render_dnsmasq(items, own_nets, digest: str = "", owner: str = "") -> str:
    """Файл записей для dnsmasq получателя. Пустой список —
    пустая строка: файл снимается, а не пишется пустым. owner — первая строка
    (комментарий): у шлюза-получателя и у резолвера админа на сервере своя.
    Текст собирает общий рендер (`common/smbdns`) — тот же, что у core для
    резолвера администратора."""
    items = clean(items, ["0.0.0.0/0"], MAX_PEER) if items else []
    if not items:
        return ""
    zones = smbdns.zones_of(str(n) for n in nets_util.parse(own_nets))
    return smbdns.render(items, zones, owner or "# awg-bot (шлюз): сервисы соседних сетей. Владелец — awg-lan-services.sh.",
                         digest or feed_hash(items))
