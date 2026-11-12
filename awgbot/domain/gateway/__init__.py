"""
gateway/ — доменная механика роли gateway (docs/ROADMAP.md, п.7, этап 1). Части пакета:

  base      замок применения, запуск команд с таймаутом, дата-классы проверки и сводки
  link      линк, обвязка (маскарад пользователей и к роутеру), ядро и версии — что
            агент видит на хосте
  monitor   гистерезис алертов, тик монитора, сводка, имя ВПС, потребление
  tgmark    путь к Telegram и GitHub: маркировка диапазонов, подсети соседей
  transit   VPN-транзит: обвязка локальной сети, свои домены, фиды по каналу
  report    что агент докладывает серверу каналом; версия сервера и адреса в
            туннеле своей сети из `role`
  ownlists  свои списки, общие для всех шлюзов, и повтор после поломки
  peersvc   сервисы соседних сетей
  bundle    операции с кнопки, метка выпуска файла, токен пометки
  egress    выход наружу через канал шлюза
  cfg/      документ конфигурации с сервера: применение по разделам, транзакции
            линка и аплинка, вопросы человеку, смена ключей линка и токена бота
  keep      копия настроек шлюза на сервере AWG: своих бэкапов у шлюза нет
  upd       команда набора обновлений с сервера AWG: проверки, ступень, ответ
  join      сопряжение: шлюз, подключённый командой, — код, секреты, конец сопряжения
  reserve/  резерв серверов: раздел reserve документа, линк к резерву, взгляд на основу
            и резерв, гостевой канал, доля ключа переезда, пересылка

Класс GatewayServices собирается здесь из миксинов частей и общих миксинов
domain/ (установка обновления и итог после перезапуска, почта, SSH). Сам
агент обновлений не ищет: только по команде сервера AWG (upd).

Агент на шлюзе условной маршрутизации: наблюдаемость линка, обвязки и железа,
алерты с гистерезисом. НИКАКОЙ механики пользователей — у шлюза нет ни пользователей,
ни выдачи, ни awg-сервера; отдельный класс, а не наследник Services, потому что
из двух с половиной тысяч строк кода работы с пользователями шлюзу не нужно ничего.

Чтения и правки хоста — через core (фасад infra/gwguard: таблицы, юнит обвязки,
скрипт обвязки, линк к резерву, интерфейсы, маршруты, свой резолвер, mDNS,
помощники локальной сети `awg-lan-*.sh` — заданиями core; фасад infra/hostfacts:
модуль ядра AWG, SMART, питание платы). Процессов агент не запускает; сам читает
только файлы — `/proc/sys/net/ipv4/ip_forward` и модуль по каталогам ядра. Каждая проба
возвращает данные, а не бросает: отказ core на тике — значение по умолчанию;
панель обязана рисоваться и на полумёртвом шлюзе — именно тогда она нужнее всего.
"""

import functools

from .base import GwCheck, GwStatus, _APPLY_LOCK, pathlib_read, log
from . import base  # noqa: F401 — модуль хелперов: тесты подменяют base.pathlib_read
from .link import LinkMixin
from .monitor import MonitorMixin
from .tgmark import TgMarkMixin
from .transit import TransitMixin
from .report import ReportMixin
from .ownlists import OwnListsMixin
from .peersvc import PeerServicesMixin
from .bundle import BundleMixin
from .reserve import GatewayReserveMixin
from .egress import EgressMixin
from .cfg import CfgMixin
from .keep import KeepMixin
from .upd import GatewayUpdMixin
from .join import GatewayJoinMixin
from awgbot.domain.selfupdate import SelfUpdateMixin
from awgbot.domain.mailmix import MailMixin
from awgbot.domain.gwssh import GwSshMixin
from awgbot.domain.services.adminaccess import AdminAccountsMixin


class GatewayServices(SelfUpdateMixin, MailMixin, GwSshMixin, AdminAccountsMixin,
                      LinkMixin, MonitorMixin, TgMarkMixin, TransitMixin, ReportMixin,
                      OwnListsMixin, PeerServicesMixin, BundleMixin, EgressMixin, CfgMixin, KeepMixin,
                      GatewayUpdMixin, GatewayJoinMixin, GatewayReserveMixin):
    """Механика агента. db — обычная Database: нужен только state (гистерезис,
    снимки); таблицы пользователей просто пустуют, и городить отдельную схему ради
    их отсутствия — усложнение без выгоды."""

    @functools.cached_property
    def agent(self):
        """Модули агента шлюза над этой же базой (идентичность, права, переезжающие области):
        собираются при первом обращении, один раз на экземпляр."""
        from awgbot.domain.gateway import agentwire
        return agentwire.build(self)

    def __init__(self, db):
        self.db = db
        # канал до ВПС: открыта ли сессия и байты через линк — пишет
        # runtime/linkclient (слот 0), читают зонд наружу и задача списков
        from awgbot.domain.channelstate import ChannelState
        self.channel = ChannelState()


__all__ = ["GatewayServices", "GwCheck", "GwStatus", "_APPLY_LOCK", "pathlib_read", "log", "base"]
