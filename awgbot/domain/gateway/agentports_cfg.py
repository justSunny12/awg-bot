"""agentports_cfg.py — порты документа конфигурации шлюза (`agent/gw/cfg`) над прежним агентом.

`_Svc` зовёт прежний метод `services` по имени в момент вызова: тесты, экраны и
сборщик эталонов провода подменяют методы на экземпляре, на подклассе и на
голой примеси (`cfg_apply_env_link`, `cfg_uplink_apply`, `rekey_state`,
`_rk_path`, `_cfg_write_private`, …), и подмена доходит до модуля. Форма вызова —
дословно прежняя: аргументы передаются так, как их передавало тело. Части,
которых у собранного объекта нет, — как прежде (`hasattr`, `callable`).
Файлы по путям прежнего агента, юнит обвязки, интерфейс и текст аплинка —
прежними методами-функциями хоста миксинов (их тоже подменяют тесты).

`_Guard` — фасад `infra.gwguard` в момент вызова (тесты подменяют его функции и
`GW_ETC`); отказ — его исключением как есть. `_Host` — файлы через прежние
помощники (`base.pathlib_read` подменяют тесты), замок применения прежнего
агента, настройки процесса, проверки документа с выводом ключа, слова о почте и
пауза повтора итога транзакции аплинка (атрибут прежнего модуля — его
подменяют тесты).
"""
from __future__ import annotations

import os

from awgbot.agent.gw.cfg.ops import Ports


class _Svc:
    def __init__(self, services) -> None:
        self._s = services

    def cfg_json(self, key: str) -> dict:
        return self._s._cfg_json(key)

    def cfg_json_set(self, key: str, value: dict) -> None:
        self._s._cfg_json_set(key, value)

    # ── шаги, которые подменяют тесты и экраны ───────────────────────────────
    def iface_nets(self):
        return self._s._cfg_iface_nets()

    def link_cidr(self) -> str:
        return self._s.cfg_link_cidr()

    def link_address(self) -> str:
        return self._s.cfg_link_address()

    def link_fixed(self):
        return self._s.cfg_link_fixed()

    def link_text(self) -> str:
        return self._s.cfg_link_text()

    def apply_env_link(self, env: dict, link_text):
        return self._s.cfg_apply_env_link(env, link_text)

    def token_apply(self, value: dict) -> dict:
        return self._s.cfg_token_apply(value)

    def uplink_apply(self, value: dict, **kw) -> dict:
        return self._s.cfg_uplink_apply(value, **kw)

    def uplink_print(self, **kw) -> str:
        return self._s.cfg_uplink_print(**kw)

    def rekey_state(self) -> dict:
        return self._s.rekey_state()

    def rk_save(self, st: dict) -> None:
        self._s._rk_save(st)

    def rk_path(self, name: str) -> str:
        return self._s._rk_path(name)

    def rk_apply_file(self, name: str) -> bool:
        return self._s._rk_apply_file(name)

    def rk_drop_files(self) -> None:
        self._s._rk_drop_files()

    def write_private(self, path: str, text: str) -> None:
        self._s._cfg_write_private(path, text)

    def token_getme(self, token: str):
        return self._s._cfg_token_getme(token)

    def token_write(self, token: str) -> None:
        self._s._cfg_token_write(token)

    def token_drop(self) -> None:
        self._s._cfg_token_drop()

    def server_caps(self) -> list[str]:
        caps = getattr(self._s, "link_server_caps", None)
        return list(caps()) if callable(caps) else []

    def admin_mirror(self) -> bool:
        from awgbot.domain import adminid
        return adminid.mirror_gateway(self._s)

    def uplink_pending_put(self, value: dict) -> dict:
        return self._s._cfg_uplink_pending_put(value)

    def uplink_pending_fill(self, value: dict) -> dict:
        return self._s._cfg_uplink_pending_fill(value)

    def uplink_pending_drop(self) -> None:
        self._s._cfg_uplink_pending_drop()

    def carries_traffic(self) -> bool:
        return self._s.carries_traffic()

    # ── хост по путям прежнего агента ────────────────────────────────────────
    def env_current(self) -> dict:
        return self._s.cfg_env_current()

    def uplink_if(self, *a) -> str:
        return self._s.cfg_uplink_if(*a)

    def uplink_text(self, *a) -> str:
        return self._s.cfg_uplink_text(*a)

    def uplink_keys(self):
        return self._s.cfg_uplink_keys()

    def link_next_path(self) -> str:
        return self._s.cfg_link_next_path()

    def link_prev_path(self) -> str:
        return self._s.cfg_link_prev_path()

    def uplink_paths(self):
        return self._s._cfg_uplink_paths()

    # ── соседи ───────────────────────────────────────────────────────────────
    def fresh_uplink(self):
        fresh = getattr(self._s, "join_fresh_uplink", None)
        return callable(fresh) and fresh()

    def join_next_open(self, msg: dict) -> dict:
        opener = getattr(self._s, "join_next_open", None)
        return opener(msg) if callable(opener) else msg

    def join_active(self):
        active = getattr(self._s, "join_active", None)
        return callable(active) and active()

    def join_linked(self) -> None:
        if hasattr(self._s, "join_linked"):
            self._s.join_linked()

    def join_doc_applied(self) -> bool:
        done = getattr(self._s, "join_doc_applied", None)
        return bool(callable(done) and done())

    def join_state(self):
        state = getattr(self._s, "join_state", None)
        return state() if callable(state) else None

    def keep_section(self) -> str:
        return self._s.keep_section() if hasattr(self._s, "keep_section") else ""

    def keep_question(self):
        return self._s.keep_question()

    def email_account(self):
        return self._s.email_account()

    def email_save(self, login, password, imap_host, imap_port, smtp_host, smtp_port) -> None:
        self._s.email_save(login, password, imap_host, imap_port, smtp_host, smtp_port)

    def email_check(self):
        return self._s.email_check()

    def has_reserve(self) -> bool:
        return hasattr(self._s, "reserve_apply")

    def reserve_apply(self, section):
        return self._s.reserve_apply(section)

    def reserve_print(self) -> str:
        return self._s.reserve_print() if hasattr(self._s, "reserve_print") else ""

    def has_quorum(self) -> bool:
        return hasattr(self._s, "quorum_apply")

    def quorum_apply(self, section):
        return self._s.quorum_apply(section)

    def quorum_print(self) -> str:
        return self._s.quorum_print() if hasattr(self._s, "quorum_print") else ""

    def invalidate_static(self) -> None:
        self._s.invalidate_static()

    def reassert_guarded(self, why: str):
        return self._s.reassert_guarded(why)

    def unit_settled(self, limit: float) -> str:
        return self._s._unit_settled(limit)

    def busy_activating(self) -> str:
        return self._s.BUSY_ACTIVATING

    def still_applying(self) -> str:
        return self._s.STILL_APPLYING

    def reasserted(self, at: float) -> None:
        self._s._last_reassert = at

    def bundle_issued_raise(self, ts: int) -> None:
        self._s.bundle_issued_raise(ts)


class _Guard:
    @property
    def error(self) -> type[Exception]:
        from awgbot.infra import gwguard
        return gwguard.GwGuardError

    def unit_set_env(self, values: dict):
        from awgbot.infra import gwguard
        return gwguard.unit_set_env(values)

    def unit_restore(self, before) -> None:
        from awgbot.infra import gwguard
        gwguard.unit_restore(before)

    def unit_env_strict(self) -> dict:
        from awgbot.infra import gwguard
        return gwguard.unit_env_strict()

    def unit_text(self) -> str:
        from awgbot.infra import gwguard
        return gwguard.unit_text()

    def link_apply(self, path: str, **kw):
        from awgbot.infra import gwguard
        return gwguard.link_apply(path, **kw)

    def link_applied_how(self, got) -> str:
        from awgbot.infra import gwguard
        return gwguard.link_applied_how(got)

    def is_busy(self, got) -> bool:
        from awgbot.infra import gwguard
        return gwguard.is_busy(got)

    def reassert(self):
        from awgbot.infra import gwguard
        return gwguard.reassert()

    def is_timeout(self, got) -> bool:
        from awgbot.infra import gwguard
        return gwguard.is_timeout(got)

    def handshake_age(self, iface: str):
        from awgbot.infra import gwguard
        return gwguard.handshake_age(iface)

    def handshake_state(self, iface: str):
        from awgbot.infra import gwguard
        return gwguard.handshake_state(iface)

    def uplink_begin(self, path: str, iface: str, keys: dict, wait: float):
        from awgbot.infra import gwguard
        return gwguard.uplink_begin(path, iface, keys, wait)

    def uplink_end(self, iface: str, **kw):
        from awgbot.infra import gwguard
        return gwguard.uplink_end(iface, **kw)

    def uplink_applied_how(self, got) -> str:
        from awgbot.infra import gwguard
        return gwguard.uplink_applied_how(got)

    def uplink_conf_path(self, iface: str) -> str:
        from awgbot.infra import gwguard
        return gwguard.uplink_conf_path(iface)

    def etc(self) -> str:
        from awgbot.infra import gwguard
        return gwguard.GW_ETC


class _Host:
    def read(self, path: str) -> str:
        from awgbot.domain.gateway import base
        return base.pathlib_read(path)

    def read_dict(self, path: str) -> dict:
        from awgbot.util import jsonfile
        return jsonfile.read_dict(path)

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def unlink(self, path: str) -> None:
        os.unlink(path)

    def mtime_ns(self, path: str) -> int:
        return os.stat(path).st_mtime_ns

    def apply_lock(self):
        from awgbot.domain.gateway import base
        return base._APPLY_LOCK

    def link_if(self) -> str:
        from awgbot.common import config
        return config.GW_LINK_IF

    def bot_token(self) -> str:
        from awgbot.common import config
        return config.BOT_TOKEN

    def handshake_max_age(self) -> int:
        from awgbot.common import settings
        return settings.get_int("app.gateway.handshake_max_age", 300)

    def check_doc(self, parsed: dict, **kw) -> dict:
        from awgbot.domain import gwcfg
        return gwcfg.check_doc(parsed, **kw)

    def check_link_rekey(self, conf: str, standing: str):
        from awgbot.domain import gwcfg
        return gwcfg.check_link_rekey(conf, standing)

    def mail_why(self, why: str) -> str:
        from awgbot.domain.notices.gateway import mail_why
        return mail_why(why)

    def mail_fix_tail(self) -> str:
        from awgbot.domain.notices.gateway import MAIL_FIX_TAIL
        return MAIL_FIX_TAIL

    def commit_retry_s(self) -> float:
        from awgbot.domain.gateway.cfg import uplinktxn
        return uplinktxn.COMMIT_RETRY_S


def ports(services) -> Ports:
    return Ports(db=lambda: services.db, svc=_Svc(services), guard=_Guard(), host=_Host())
