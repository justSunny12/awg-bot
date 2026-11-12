"""agentports_join.py — порты сопряжения на агенте шлюза (`agent/gw/join`) над прежним агентом.

Пути файла сопряжения и файла хода — атрибуты прежнего объекта в момент вызова
(тесты ставят свои на экземпляр, по умолчанию — атрибуты модуля `join`, их
подменяет терминал и тесты). Имя хоста — функцией прежнего модуля `join`
(сборщик эталонов подменяет его `socket`). Эфемерная пара и ключ сопряжения —
в `__dict__` прежнего объекта, как прежде: их подкладывает и проверяет
прежний код и тесты. Прочее — прежними методами `services` по имени в момент
вызова; части, которых у объекта нет, — как прежде.
"""
from __future__ import annotations

import os

from awgbot.agent.gw.join.ops import Ports
from awgbot.util import jsonfile


class _Files:
    def __init__(self, services) -> None:
        self._s = services

    def read(self) -> dict:
        return jsonfile.read_dict(self._s._join_file)

    def write(self, data: dict) -> None:
        jsonfile.write(self._s._join_file, data)

    def remove(self) -> None:
        os.remove(self._s._join_file)

    def status_read(self) -> dict:
        return jsonfile.read_dict(self._s._join_status_file)

    def status_write(self, data: dict) -> None:
        jsonfile.write(self._s._join_status_file, data)

    def hostname(self) -> str:
        from awgbot.domain.gateway import join
        return join._hostname()

    def join_finish(self, channel_port: int):
        from awgbot.infra import gwguard
        return gwguard.join_finish(channel_port)

    def bot_token(self) -> str:
        from awgbot.common import config
        return config.BOT_TOKEN


class _Session:
    def __init__(self, services) -> None:
        self._s = services

    def eph(self):
        return self._s.__dict__.get("_join_eph")

    def eph_put(self, pair) -> None:
        self._s.__dict__["_join_eph"] = pair

    def kp(self):
        return self._s.__dict__.get("_join_kp")

    def kp_put(self, key: bytes) -> None:
        self._s.__dict__["_join_kp"] = key

    def drop(self) -> None:
        self._s.__dict__.pop("_join_eph", None)
        self._s.__dict__.pop("_join_kp", None)


class _Svc:
    def __init__(self, services) -> None:
        self._s = services

    def join_state(self) -> dict:
        return self._s.join_state()

    def join_save(self, data: dict) -> None:
        self._s._join_save(data)

    def rekey_state(self):
        rk = getattr(self._s, "rekey_state", None)
        return rk() if callable(rk) else None

    def env_set(self, key: str, value: str | None) -> None:
        self._s._join_env_set(key, value)

    def first_start_note(self, fresh_db: bool) -> None:
        self._s.first_start_note(fresh_db)

    def installed_report_done(self) -> None:
        self._s.installed_report_done()

    def token_note_clear(self) -> None:
        if hasattr(self._s, "cfg_token_note_clear"):
            self._s.cfg_token_note_clear()

    def bot_username(self) -> str:
        return getattr(self._s, "bot_username", "") or ""


def ports(services) -> Ports:
    return Ports(files=_Files(services), session=_Session(services), svc=_Svc(services))
