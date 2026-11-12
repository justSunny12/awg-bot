"""
gwchannel/ — сторона ВПС: приём того, что привёз канал линка (части: session, snapshot,
own, services, settings, feeds, card, claim, cfg — по смыслу сообщений;
smbtunnel — «SMB в туннеле»: записи резолвера админа из SMB всех слотов;
keep — копия настроек шлюза для бэкапа сервера; версии агентов для набора
обновлений — domain/fleet/plan.py).

Тела — у модуля канала конфигурации агента (`agent/slots/chan/ops.py`, части —
пакеты `agent/slots/{session,snapshot,svc,own,feeds,keep,cfg,smb}/`), порты
модуля — `agentports_slots_chan.py`. Здесь прежние имена методов и ключей и то,
что читает хост под подменами тестов (конфиги линка, файл фидов, время отправки
по поясу показа); своей логики у пакета нет, кроме строк расхождения для слоя
текстов (`drift_lines`).

У модуля — хранение, сверка и решение, что доставить шлюзу. Снимок рисуется на
экранах и сравнивается с тем, что ВПС сам же выдал в конфигурации; расхождение
определяет, какие настройки уйдут каналом (этап 2). Фиды локальной сети для
шлюзов ВПС качает он же (этап 3); у него же канон своих списков, общих для
всех шлюзов, — слияние правок шлюзов и строка карточки слота. В автомат переключения слотов снимок не
входит: данные приехали с чужой машины, и доверять им выбор пути было бы
странно.

Два времени, а не одно, — намеренно. Возраст снимка считается от времени
ПРИЁМА по часам ВПС; `ts` шлюза хранится справочно. Шлюз без RTC, поднявшаяся
раньше сети, нарисовала бы «состояние два часа назад» у совершенно свежего
снимка или, при ошибке в другую сторону, «минус три минуты».
"""
from .common import drift_lines      # noqa: F401
from .session import SessionMixin
from .snapshot import SnapshotMixin
from .own import OwnListsMixin
from .services import ServicesMixin
from .settings import SettingsMixin
from .feeds import FeedsMixin
from .card import CardMixin
from .claim import ClaimMixin
from .cfg import CfgMixin
from .smbtunnel import SmbTunnelMixin
from .keep import KeepMixin


class GwChannelMixin(SessionMixin, SnapshotMixin, OwnListsMixin, ServicesMixin,
                     SettingsMixin, FeedsMixin, CardMixin, ClaimMixin, CfgMixin, SmbTunnelMixin,
                     KeepMixin):
    """Сторона ВПС канала линка — собирается из частей пакета (см. шапку)."""


__all__ = ["GwChannelMixin", "drift_lines"]
