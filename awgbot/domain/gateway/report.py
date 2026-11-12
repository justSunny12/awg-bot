"""report.py — что агент докладывает серверу каналом и что знает о сервере из
`role`: первый выход, роль слота и возможности сервера,
версия сервера (условие `needs_main` при команде обновления), адреса в туннеле своей сети (только показ), пометка.

Тела — у модуля доклада агента шлюза (`agent/gw/report/`), порты —
`agentports_report.py`; здесь прежние имена методов и ключей."""

from __future__ import annotations

from awgbot.agent.gw.report import _body
from awgbot.domain.gateway.agentmods import gw


class ReportMixin:
    """Что агент докладывает серверу каналом: первый выход, итог применения, роль слота, пометка."""
    # ── первый выход на связь после установки — серверу каналом ─────────────
    _FIRST_START_KEY = _body.FIRST_START_KEY
    _INSTALLED_SENT_KEY = _body.INSTALLED_SENT_KEY
    _INSTALLED_REPORT_WINDOW_S = _body.INSTALLED_REPORT_WINDOW_S

    def first_start_note(self, fresh_db: bool) -> None:
        """Отметить первый запуск агента — только когда базы до этого запуска не
        было (её создал установщик). Повторные запуски отметку не двигают."""
        gw(self).report.first_start_note(fresh_db)

    def installed_report_pending(self) -> bool:
        """Сказать ли серверу «установлен»: один раз, и только если агент
        впервые запустился меньше часа назад."""
        return gw(self).report.installed_report_pending()

    def installed_report_done(self) -> None:
        gw(self).report.installed_report_done()

    # ── роль слота и диагностика по каналу ──
    _LINK_ROLE_KEY = _body.LINK_ROLE_KEY
    _LINK_STANDBY_KEY = _body.LINK_STANDBY_KEY
    _LINK_SLOT_NAME_KEY = _body.LINK_SLOT_NAME_KEY
    _LINK_SERVER_CAPS_KEY = _body.LINK_SERVER_CAPS_KEY
    _LINK_SERVER_VERSION_KEY = _body.LINK_SERVER_VERSION_KEY
    _LINK_LAN_VIRTUAL_KEY = _body.LINK_LAN_VIRTUAL_KEY
    _LINK_SERVER_BOT_KEY = _body.LINK_SERVER_BOT_KEY

    def set_link_role(self, active: bool, standby=None, name=None, caps=None, server=...,
                      lan_virtual=..., bot=...) -> None:
        """Роль этого шлюза, как её видит сервер: несёт он трафик или в резерве;
        standby, name, caps, server (версия сервера AWG), lan_virtual (адреса в
        туннеле своей сети), bot (username бота сервера). server и lan_virtual не
        переданы вовсе (...) — сохранённое не трогаем."""
        gw(self).report.set_link_role(active, standby, name, caps, server, lan_virtual, bot)

    def link_role(self) -> str:
        """active | standby | "" — сервер не сообщал (канала нет)."""
        return gw(self).report.link_role()

    def link_standby_known(self):
        """True — другой шлюз есть, False — нет, None — сервер не говорил."""
        return gw(self).report.link_standby_known()

    def link_server_bot(self) -> dict:
        """{'username'} бота сервера AWG из `role`; сервер не говорил — пусто."""
        return gw(self).report.link_server_bot()

    def link_server_caps(self) -> list[str]:
        """Возможности сервера из его первого `role`; пусто — сервер прежний или не говорил."""
        return gw(self).report.link_server_caps()

    def server_version(self) -> str:
        """Версия сервера AWG из последнего `role`: «3.3.0»; «old» — сервер
        старше 3.3.0 (версию не шлёт); "" — `role` с версией ещё не приходил."""
        return gw(self).report.server_version()

    def lan_virtual(self) -> list[str]:
        """Адреса в туннеле своей сети по последнему `role`: как сеть видна
        снаружи шлюза — устройствам администратора и подсетям других шлюзов. Пусто —
        сервер старше 3.3.0, подсетей нет или адреса в туннеле выключены."""
        return gw(self).report.lan_virtual()

    def link_slot_name(self) -> str:
        return gw(self).report.link_slot_name()

    def carries_traffic(self) -> bool:
        """Шлюз сейчас несёт трафик пользователей: сервер назначил его активным и
        линк жив по последнему снимку."""
        return gw(self).report.carries_traffic()

    def _rf_note(self, text: str) -> str:
        """Хвост «РФ-доступ … не работает» к алерту — только если шлюз нёс
        трафик и резерва, на который сервер мог переключиться, нет."""
        return gw(self).report.rf_note(text)
