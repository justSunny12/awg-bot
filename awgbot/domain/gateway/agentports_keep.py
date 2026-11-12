"""agentports_keep.py — порты копии настроек шлюза (`agent/gw/keep`) над прежним агентом.

Каждая операция зовёт прежний метод `services` по имени в момент вызова (сборщик
эталонов провода подменяет `keep_collect` на примеси, экраны — почту); части,
которых у собранного объекта нет, — как прежде (`hasattr`). Настройки, файл
файервола и джиттер — функциями прежних модулей в момент вызова (тесты
подменяют `settings.*`, `gwguard.*`). Памятка документа пишется прежним
помощником документа — тем же ключом и формой.
"""
from __future__ import annotations

from awgbot.agent.gw.keep.ops import Ports


class _Svc:
    def __init__(self, services) -> None:
        self._s = services

    def keep_collect(self) -> dict:
        return self._s.keep_collect()

    def has_cfg_keep(self) -> bool:
        return hasattr(self._s, "cfg_keep")

    def cfg_keep(self) -> dict:
        return self._s.cfg_keep()

    def cfg_keep_put(self, value: dict) -> None:
        self._s._cfg_json_set(self._s._CFG_KEEP_KEY, value)

    def email_account(self):
        return self._s.email_account()

    def email_save(self, login, password, imap_host, imap_port, smtp_host, smtp_port) -> None:
        self._s.email_save(login, password, imap_host, imap_port, smtp_host, smtp_port)

    def can_reassert(self) -> bool:
        return hasattr(self._s, "reassert_guarded")

    def reassert_guarded(self, why: str):
        return self._s.reassert_guarded(why)

    def reassert_throttled(self, why: str) -> bool:
        return self._s._reassert_throttled(why) if hasattr(self._s, "_reassert_throttled") else False


class _Host:
    @property
    def settings_error(self) -> type[Exception]:
        from awgbot.common import settings
        return settings.SettingsWriteError

    def setting(self, key: str):
        from awgbot.common import settings
        return settings.get(key)

    def setting_put(self, key: str, value) -> None:
        from awgbot.common import settings
        settings.set_value(key, value)

    def settings_drop(self, keys: list[str]) -> None:
        from awgbot.common import settings
        settings.drop_keys(keys)

    def fw_env(self) -> dict:
        from awgbot.infra import gwguard
        return gwguard.read_env()

    def fw_check(self, key: str, value: str) -> None:
        from awgbot.infra import gwguard
        gwguard._check_env_value(key, value)

    def fw_write(self, values: dict) -> None:
        from awgbot.infra import gwguard
        gwguard.write_env(**values)

    def jitter(self, seconds: float) -> float:
        from awgbot.util import backoff
        return backoff.jitter(seconds)

    def keep_failed(self, why: str) -> str:
        from awgbot.domain.notices.gateway import keep_failed
        return keep_failed(why)

    def keep_received(self, groups: list[str], at_iso: str) -> str:
        from awgbot.domain.notices.gateway import keep_received
        return keep_received(groups, at_iso)


def ports(services) -> Ports:
    return Ports(db=lambda: services.db, svc=_Svc(services), host=_Host())
