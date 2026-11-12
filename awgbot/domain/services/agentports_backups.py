"""
agentports_backups.py — порты модуля копий агента над прежним слоем.

Каждая операция зовёт прежний метод `services`, слой базы или фасад по имени в
момент вызова: тесты подменяют методы на экземпляре (`db_snapshot_bytes`,
`make_backup`, `backup_rekey_busy`, `_wait`, `gateway_rekey_active`,
`email_account`, …), атрибуты фасадов и настроек (`awg.read_local`,
`detach.spawn_detached`, `meta.ROOT_DIR`, `awglock.generation`, `config.*`,
`settings.*`) и сроки на прежнем пути (`EVENT_SETTLE_S` прежнего пакета,
`RESTORE_WAIT_MIN` текстов копий), и подмена доходит до модуля. Где прежний код
спрашивал `hasattr` о соседе, порт молчит, если соседа нет: так тот же модуль
собирается и над снимком `awg-bot backup` (только база).

Файлы хоста (настройки, окружение, конфиги линков, каталог копий, маркеры
восстановления) — здесь, как читались и писались прежде: операции службы хоста
для них появятся вместе с раскладкой каталогов частей.

Память процесса (частичная ли последняя копия) — одна на экземпляр прежнего слоя.

Слиянию возврата с резерва (`merge_return`) соседей прежнего слоя ставит прежний
путь тела слияния при импорте (`merge_neighbours`): сборка модуля его импортирует.
"""
from __future__ import annotations

import os
from pathlib import Path

from awgbot.agent.backups.live import Live
from awgbot.agent.backups.ops import Backups, Ports
from awgbot.common import config


class _Slots:
    def __init__(self, services) -> None:
        self._s = services

    def gateways(self):
        return self._s.db.gateways()

    def gateway(self, slot):
        return self._s.db.gateway(slot)

    def name(self, gw):
        return self._s._gw_name(gw)

    def seen(self, slot):
        return self._s.db.get_state(f"gwlink_seen_{slot}") or ""

    def keep(self, slot):
        return self._s.db.get_state_json(f"gwkeep_{int(slot)}", {})

    def session(self, slot):
        return hasattr(self._s, "gwlink_session") and self._s.gwlink_session(slot)

    def caps(self, slot):
        return self._s.gwlink_agent_caps(slot)

    def join_busy(self):
        return self._s.gwjoin_busy_slot()

    def rekey_active(self, slot):
        return self._s.gateway_rekey_active(slot)


class _Reserve:
    def __init__(self, services) -> None:
        self._s = services

    def peer(self):
        db = self._s.db
        return db.reserve_peer() if hasattr(db, "reserve_peer") else None

    def invite_live(self):
        return hasattr(self._s, "reserve_invite_live") and bool(self._s.reserve_invite_live())

    def refuse_if_away(self) -> None:
        if hasattr(self._s, "reserve_refuse_if_away"):
            self._s.reserve_refuse_if_away()


class _Mail:
    def __init__(self, services) -> None:
        self._s = services

    def account(self):
        return self._s.email_account()

    def send(self, account, to, subject, body, attachments) -> None:
        from awgbot.infra import mail
        mail.send_mail(account, to, subject, body, attachments=attachments)

    def mark_ok(self) -> None:
        self._s._email_mark_ok()

    def refuse(self, text):
        from awgbot.infra import mail
        raise mail.MailError(text)


class _Label:
    def __init__(self, services) -> None:
        self._s = services

    def build(self, role):
        from awgbot.domain.backup import meta
        return meta.build(getattr(self._s, "db", None), role)

    def read(self, plain):
        from awgbot.domain.backup import meta
        return meta.read(plain)

    def check(self, label, *, admin_id_copy, chat, db=None):
        from awgbot.domain.backup import meta
        return meta.check(label, admin_id_copy=admin_id_copy, chat=chat, db=db, here=self._admins)

    def _admins(self):
        """Привязки Telegram здешнего администратора; без агента (снимок `awg-bot
        backup`) или без администратора — пусто."""
        if not hasattr(self._s, "agent"):
            return ()
        admin = self._s.agent.identity.admin()
        return tuple(b.subject for b in admin.bindings if b.provider == "telegram") if admin is not None else ()

    def env_admin_id(self, raw_env):
        from awgbot.domain.backup import meta
        return meta.env_admin_id(raw_env)

    def step_refused(self, why, detail):
        from awgbot.domain.backup import meta
        return meta.step_words(why, detail)

    def installed_digest(self):
        from awgbot.domain.backup import meta
        return meta.installed_digest(getattr(self._s, "db", None))

    def root_dir(self):
        from awgbot.domain.backup import meta
        return meta.ROOT_DIR


class _Release:
    def __init__(self, services) -> None:
        self._s = services

    def meta_cache(self):
        return self._s._update_meta_cache() if hasattr(self._s, "_update_meta_cache") else None

    def plan(self, label, *, meta_cache, installed_release):
        from awgbot.domain.fleet import restore as fleet_restore
        return fleet_restore.plan_release(label, meta_cache=meta_cache, installed_release=installed_release)

    def public(self, rel):
        from awgbot.domain.fleet import restore as fleet_restore
        return fleet_restore.public(rel)

    def same(self):
        from awgbot.domain.fleet import restore as fleet_restore
        return fleet_restore.SAME

    def fetch(self, rel):
        from awgbot.domain.fleet import restore as fleet_restore
        return fleet_restore.fetch_release(rel)

    def refuse(self, text):
        from awgbot.infra import updates
        raise updates.UpdateError(text)


class _Crypt:
    def magic(self):
        from awgbot.util import secrets_util
        return secrets_util.MAGIC

    def mode(self, blob):
        from awgbot.util import secrets_util
        return secrets_util.inspect_mode(blob)

    def encrypt(self, raw, kwargs):
        from awgbot.util import secrets_util
        return secrets_util.encrypt(raw, **kwargs)

    def decrypt(self, blob, kwargs):
        from awgbot.util import secrets_util
        return secrets_util.decrypt(blob, **kwargs)


class Files:
    """Файлы хоста. Без экземпляра прежнего слоя: маркеры восстановления и ротацию
    каталога копий прежний слой зовёт и с класса."""

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def read_text(self, path):
        return Path(path).read_text(encoding="utf-8")

    def glob(self, folder, pattern):
        return list(Path(folder).glob(pattern))

    def conf_yamls(self, conf_dir):
        import glob
        return sorted(glob.glob(os.path.join(str(conf_dir), "*.yaml")))

    def mtime(self, path):
        return Path(path).stat().st_mtime

    def exists(self, path):
        return os.path.exists(path)

    def mkdir(self, path, mode=None) -> None:
        if mode is None:
            Path(path).mkdir(parents=True, exist_ok=True)
        else:
            Path(path).mkdir(parents=True, exist_ok=True, mode=mode)

    def write_new(self, path, data) -> None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)

    def write_text(self, path, text) -> None:
        Path(path).write_text(text, encoding="utf-8")

    def write_private(self, path, data) -> None:
        from awgbot.util import fsatomic
        fsatomic.write_private_bytes(path, data)

    def chmod(self, path, mode) -> None:
        Path(path).chmod(mode)

    def unlink(self, path) -> None:
        Path(path).unlink()


class Host:
    """Конфиг интерфейса AWG и запуск вне своей контрольной группы. Без экземпляра:
    запуск восстановления прежний слой зовёт и с класса."""

    def awg_conf(self):
        from awgbot.infra import awg
        try:
            return awg.read_local(config.CONF_PATH)
        except awg.AwgError:
            return None

    def spawn(self, argv, unit_prefix) -> None:
        from awgbot.infra import detach
        detach.spawn_detached(argv, unit_prefix=unit_prefix)


class _Setup:
    def __init__(self, services) -> None:
        self._s = services

    def db_path(self):
        return config.DB_PATH

    def db_file(self):
        return getattr(getattr(self._s, "db", None), "path", None)

    def conf_dir(self):
        return config.CONF_DIR

    def env_path(self):
        return config.ENV_PATH

    def backup_dir(self):
        return config.BACKUP_DIR

    def data_dir(self):
        return config.DATA_DIR

    def base_dir(self):
        return config.BASE_DIR

    def awg_dir(self):
        return config.AWG_DIR

    def awg_interface(self):
        return config.AWG_INTERFACE

    def backup_enabled(self):
        from awgbot.common import settings
        return settings.get_bool("app.scheduler.backup_enabled", True)

    def backup_channel(self):
        from awgbot.common import settings
        return settings.get("app.scheduler.backup_channel", "telegram")

    def event_settle_s(self):
        from awgbot.domain.services import backups
        return backups.EVENT_SETTLE_S

    def restore_wait_min(self):
        from awgbot.domain.notices import backup as nb
        return nb.RESTORE_WAIT_MIN

    def schema(self):
        return self._s.db.schema_statements()                # операторы схемы отдаёт слой базы


class _Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def snapshot(self, path):
        return self._s.db_snapshot_bytes(path)

    def make(self):
        return self._s.make_backup()

    def rekey_busy(self):
        return self._s.backup_rekey_busy()

    def wait(self):
        return self._s._wait()


def site():
    """Место плана восстановления — то же, что ставит прежний путь плана."""
    from awgbot.domain.backup import plan
    return plan.SITE


def merge_neighbours() -> None:
    """Соседи тела слияния (`agent/backups/merge`) — часы показа, общие имена строк
    пары, белый список состояния пакета, слой базы — ставит его прежний путь при
    импорте."""
    import awgbot.domain.backup.merge.reserve  # noqa: F401 — прежний путь ставит телу соседей


def live(services) -> Live:
    """Память процесса копий экземпляра `services` — одна, сколько бы раз модуль ни собрался."""
    got: Live = services.__dict__.setdefault("_backups_live", Live())
    return got


def ports(services) -> Ports:
    merge_neighbours()
    return Ports(slots=_Slots(services), reserve=_Reserve(services), mail=_Mail(services), label=_Label(services),
                 release=_Release(services), crypt=_Crypt(), files=Files(), host=Host(), setup=_Setup(services),
                 hooks=_Hooks(services), site=site(), live=live(services))


class _Alone:
    """Сборка модуля копий без агента — снимку `awg-bot backup`: у него только база."""

    def __init__(self, backups: Backups) -> None:
        self.backups = backups


def alone(host) -> _Alone:
    """Модуль копий над базой `host.db` без остальных модулей агента: часы — те же
    помощники времени, что у прежнего слоя."""
    from awgbot.agent.kernel.clock import Clock
    from awgbot.util import timeutil
    clock = Clock(now=lambda: timeutil.now())
    return _Alone(Backups(host.db._kernel, clock=clock, ports=ports(host)))
