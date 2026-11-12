"""
routing/ — условная маршрутизация («🇷🇺 РФ-доступ»): прежние имена методов над
модулем маршрутизации агента (`agent/routing/`), порты модуля —
`agentports_routing.py`. Своей логики у пакета нет. Части пакета:

  access     обвязка, доступ профилям и устройствам, личный список доменов
  reconcile  реконсиляция таблиц и источники списков
  liveness   живость слотов: стрики, окно доступности, объявления, зонды
  coldstart  холодный старт: выбор активного слота при старте
  notes      тексты уведомлений маршрутизации
  common     журнал и тексты — те же объекты, что у модуля

RoutingMixin — составной миксин частей под прежним именем.
"""

from .access import RoutingAccessMixin
from .reconcile import RoutingReconcileMixin
from .liveness import RoutingLivenessMixin
from .coldstart import RoutingColdStartMixin
from .notes import RoutingNotesMixin


class RoutingMixin(RoutingAccessMixin, RoutingReconcileMixin, RoutingLivenessMixin, RoutingColdStartMixin, RoutingNotesMixin):
    pass
