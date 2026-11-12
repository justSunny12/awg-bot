"""link.py — скрипт линка и сборка файла конфигурации шлюза.

Тело — у модуля слотов агента (`agent/slots/link/_script.py`); здесь прежние имена
методов и то, что читает файлы хоста для порта модуля: юниты линка, ключ линка и
живой конфиг линка (оба — у службы хоста).
"""

from __future__ import annotations

import os
from awgbot.common import config
from awgbot.domain.services.types import Notification, ServiceError


def link_conf_params(link_if: str) -> tuple[int, str]:
    """(порт, подсеть) живого конфига линка на стороне сервера — порту модуля."""
    from awgbot.infra.db.schema import _link_conf_params
    return _link_conf_params(link_if)


class LinkScriptMixin:
    """Скрипт линка и сборка файла конфигурации шлюза."""
    # ── скрипт линка ─────────────────────────────────────────────────────────
    def _run_link_script(self, mode: str, env: dict | None = None) -> None:
        """Режим скрипта линка слота (`install/routing-link-setup.sh`) — у службы
        хоста: параметры слота окружением по её перечню, окружение бота скрипту
        не достаётся. Отказ скрипта, срок, отказ службы — ServiceError словами."""
        self.agent.link.run_link_script(mode, env)

    _LEGACY_LINK_UNIT = "/etc/systemd/system/awg-link.service"
    _LINK_UNIT_TEMPLATE = "/etc/systemd/system/awg-link@.service"

    def _link_units_stale(self) -> bool:
        """Старый юнит ещё есть, либо шаблон поставлен прежней версией (ExecStop
        абсолютным путём к awg-quick, из-за чего перезапуск не опускал линк)."""
        if os.path.exists(self._LEGACY_LINK_UNIT):
            return True
        try:
            with open(self._LINK_UNIT_TEMPLATE, encoding="utf-8") as f:
                return "--down" not in f.read()
        except OSError:
            return False

    def gateway_units_migrate(self) -> bool:
        """Юнит первого линка — на шаблон awg-link@, а шаблон прежней версии — на текущий. Сам по себе переезд
        случился бы на первом ребуте ВПС (реассерт зовёт юнит); ждать его
        незачем — зовём --reassert явно один раз. Возвращает, был ли переезд."""
        return self.agent.link.units_migrate()

    _SYS_NET = "/sys/class/net"

    def gateway_links_adopt(self) -> list[str]:
        """Слоты с конфигом линка, чей интерфейс не поднят (бэкап восстановлен
        на пустом сервере, --adopt в restore не прошёл): --adopt — шаблон,
        экземпляр, подъём; идемпотентен, повторяется на каждом старте, пока
        линк не встанет. Возвращает принятые линки."""
        return self.agent.link.links_adopt()

    def gateway_sync_link_ports(self) -> list[Notification]:
        """Порт линка слота — по живому конфигу на ВПС: ручной порт — просьба
        вернуть согласованный (по разу на каждый ручной порт; вернули — молча)."""
        return self.agent.link.sync_link_ports()

    def _gw_firewall_refresh(self, strict: bool = False) -> None:
        """Порт нового линка (и снятие старого) и карантин сопряжения — в
        таблицу хоста сразу. strict — отказ поднимается (выпуск команды
        подключения без карантина не идёт)."""
        self.agent.link.firewall_refresh(strict)

    def _slot_env(self, gw) -> dict:
        """Окружение скрипта линка для слота: имя интерфейса, порт, /30, хост
        Endpoint и keepalive линка; слот не по форме — ServiceError."""
        return self.agent.link.slot_env(gw)

    # ── ключ линка ───────────────────────────────────────────────────────────

    def _link_privkey(self, gw=None) -> str:
        from awgbot.infra import hostfiles
        from awgbot.util import bundlecrypt
        link_if = gw.link_if if gw is not None else (config.ROUTING_GW_INTERFACE or "awglink")
        try:
            # шлюзовая сторона с закрытым ключом шлюза — у службы хоста: каталог /root процессу закрыт
            return bundlecrypt.read_privkey(hostfiles.side(link_if))
        except (OSError, hostfiles.HostFilesRefused, ValueError) as e:
            raise ServiceError(f"ключ линка не прочитан: {e}")
