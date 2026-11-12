"""prints.py — отпечатки того, что стоит на шлюзе: разделы документа для снимка канала.

Тела — у модуля документа агента шлюза (`agent/gw/cfg/_prints.py`); здесь
прежние имена методов и ключей и то, что смотрит на хост для портов модуля:
строки юнита обвязки и установленный конфиг линка.
"""
from __future__ import annotations

from awgbot.agent.gw.cfg import _prints
from awgbot.common import config
from awgbot.domain import gwcfg
from awgbot.domain.gateway.agentmods import gw

from ..base import pathlib_read


class CfgPrintsMixin:
    _CFG_GEN_KEY = _prints.GWCFG_GEN_KEY              # поколение последнего применённого документа
    _CFG_HASH_KEY = _prints.GWCFG_HASH_KEY            # его отпечаток

    # ── что стоит ────────────────────────────────────────────────────────────

    def cfg_env_current(self) -> dict:
        """Раздел env по юниту обвязки. Юнит — то, с чем
        скрипт стартует при каждой загрузке; память агента о применении тут ни
        при чём."""
        from awgbot.infra import gwguard
        return {k: " ".join(gwguard.unit_env(k).split()) for k in gwcfg.ENV_KEYS}

    def cfg_link_text(self) -> str:
        try:
            return pathlib_read(config.GW_LINK_CONF)
        except OSError:
            return ""

    def cfg_link_conf(self):
        """Разобранный установленный конфиг линка или None (нет файла, не разбирается)."""
        return gw(self).cfg.link_conf()

    def cfg_link_address(self) -> str:
        """Адрес линка шлюзовой стороны из установленного конфига («10.99.99.2/30»)."""
        return gw(self).cfg.link_address()

    def cfg_link_cidr(self) -> str:
        """/30 линка по установленному конфигу."""
        return gw(self).cfg.link_cidr()

    def cfg_link_fixed(self) -> dict:
        """Ключи, PSK и обфускация стоящего линка — то, что документ менять не вправе."""
        return gw(self).cfg.link_fixed()

    def cfg_mail_print(self) -> str:
        return gw(self).cfg.mail_print()

    def cfg_spoken(self) -> bool:
        """Говорит ли шлюз с сервером новой формой канала (сервер назвал её в `role`)."""
        return bool(gw(self).cfg.spoken())

    def cfg_fingerprints(self) -> dict:
        """Поле `cfg` снимка: поколение последнего применённого документа и
        отпечатки разделов по стоящему. Всё из локального — инвариант снимка."""
        return gw(self).cfg.fingerprints()
