"""
base.py — основание Services: конструктор, общие атрибуты и помощник
экранирования для текстов уведомлений.
"""
from __future__ import annotations

import functools


def _e(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


class ServicesBase:
    # username бота — для deep-link'ов в текстах (t.me/<bot>?start=…); main
    # кладёт его после getMe. Пусто — ссылки не рисуются, текст остаётся текстом.
    bot_username: str = ""
    bot_name: str = ""          # имя профиля бота (агент отдаёт его серверу снимком канала)
    # Доставка каналом сразу после правки из чата (ставит linkserver на ВПС):
    # адреса SSH, подсети, режим без VPN, связь подсетей не ждут такта сверки.
    channel_touch = None
    # Операции модуля слотов из потоков исполнителя (ставит тот же слушатель): предложение новых
    # ключей линка слоту сейчас с ожиданием отправки и «сессия слота открыта»
    channel_rekey = None
    channel_online = None
    # шаг сессии сопряжения шлюза из операций кода и отмены (ставит тот же слушатель)
    channel_join = None
    # Шаги канала пары действиям модуля резерва из потоков исполнителя (ставит канал пары при подъёме)
    pair_steps = None

    def _channel_touch(self) -> None:
        fn = getattr(self, "channel_touch", None)
        if fn is None:
            return
        try:
            fn()
        except Exception as e:                                # noqa: BLE001
            import logging
            logging.getLogger("awgbot.services").warning("канал линка: доставка не запрошена: %s", e)

    # ── ссылки в текстах уведомлений: имя объекта — переход на его экран ────
    # (/start <payload>; без username бота — просто имя)

    def _link(self, payload: str, label: str) -> str:
        if not self.bot_username:
            return _e(label)
        return f'<a href="https://t.me/{self.bot_username}?start={payload}">{_e(label)}</a>'

    def cl_link(self, client) -> str:
        """Имя профиля — ссылка на его карточку у админа (cl-<id>); у профиля
        самого админа карточки нет — простым текстом."""
        from awgbot.common import config
        if client is None:
            return "?"
        if getattr(client, "tg_id", 0) == config.ADMIN_ID:
            return _e(client.name)
        return self._link(f"cl-{int(client.id)}", client.name)

    def dev_link(self, dev) -> str:
        """Имя устройства — ссылка на его карточку (dev-<id>): у админа — своя,
        у пользователя и гостя — своё или удерживаемое."""
        if dev is None:
            return "?"
        return self._link(f"dev-{int(dev.id)}", f"«{dev.name}»")

    @functools.cached_property
    def agent(self):
        """Модули агента над этой же базой (идентичность, права, переезжающие области):
        собираются при первом обращении, один раз на экземпляр."""
        from awgbot.domain.services import agentwire
        return agentwire.build(self)

    @functools.cached_property
    def rsv_gwaddr(self):
        """Адрес второго сервера по линку пары и подсказка о нём его шлюзам (правило и память
        процесса — `agent/reserve/session/gwaddr.py`): одна на экземпляр."""
        from awgbot.agent.reserve.session.gwaddr import Hints
        return Hints()

    @functools.cached_property
    def rsv_probeaddr(self):
        """Подстановка того же адреса в свой зонд кворума ко второму серверу
        (`agent/reserve/quorum/probeaddr.py`): адрес берёт у `rsv_gwaddr`."""
        from awgbot.agent.reserve.quorum.probeaddr import ProbeAddr
        hints = self.rsv_gwaddr
        return ProbeAddr(lambda: hints.addr)

    def __init__(self, db):
        self.db = db
        # канал линка: сессии и байты по слоту — пишет runtime/linkserver,
        # читает зонд живости (домен не заглядывает в runtime)
        from awgbot.domain.channelstate import ChannelState
        self.channel = ChannelState()
