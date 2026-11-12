"""
tools/firewall_facts.py — часть `awg-bot firewall`: то, что вывод команды
показывает, а договор модуля файервола агента пока не отдаёт, — подсети
туннеля, порты AWG, прочие порты из настроек, набор устройств администратора
в ядре, имя таблицы и файла загрузки, срок проверки по умолчанию.

Читается так же, как читала команда до сокета агента: файлы конфигурации AWG и
настройки установки, набор — чтением у службы хоста. База не открывается, на
хосте ничего не ставится. Уходит, когда это отдаст договор.
"""
from __future__ import annotations

from awgbot.common import settings
from awgbot.infra import nftguard
from awgbot.infra.nftguard.collect import zone_link_ports
from tools.firewall_trial import Fail

TABLE = nftguard.TABLE
RULES_FILE = nftguard.RULES_FILE
SECONDS = nftguard.ROLLBACK_SECONDS      # срок проверки входа, если не назван


def tunnel_nets() -> list[str]:
    return list(nftguard.tunnel_nets())


def udp_ports() -> list[int]:
    """Входящие порты AWG: интерфейсы сервера, линки шлюзов, линки шлюзов основы у резерва."""
    return list(nftguard.listen_ports()) + list(zone_link_ports())


def open_ports(key: str) -> list[int]:
    """Прочие порты хоста из настроек (`app.firewall.open_tcp`, `open_udp`) — как их берёт таблица."""
    return list(nftguard._ports_from_conf(settings.get(key, [])))


def live_admin() -> set[str] | None:
    """Набор устройств администратора в ядре; `None` — таблицы или набора нет."""
    try:
        return nftguard.live_set(nftguard.SET_TUNNEL_ADMIN)
    except nftguard.GuardError as e:
        raise Fail(str(e)) from None
