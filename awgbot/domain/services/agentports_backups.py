"""
agentports_backups.py — порты модуля копий агента над прежним слоем.

Каждая операция зовёт прежний метод `services`, слой базы или фасад по имени в
момент вызова: тесты подменяют методы на экземпляре (`db_snapshot_bytes`,
`make_backup`, `backup_rekey_busy`, `_wait`, `gateway_rekey_active`,
`email_account`, `backup_channel`, `email_send_backup`, `backup_event_take`,
`backup_event_paths`, `backup_event_done`, …), атрибуты фасадов и настроек (`awg.read_local`,
`updates.install.restore`, `meta.ROOT_DIR`, `awglock.generation`, `config.*`,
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

Операциям договора, собранным из тел: исход правила приёма кодом — тем же
правилом, из которого метка строит слова (`meta.accept`, `meta.words`); код
отказа перехода на выпуск копии — по его словам, сверкой с теми же функциями
слов, которыми план выпуска их записал; отказ резерва — те же условия в том же
порядке, что у отказа прежними словами; письмо с копией — прежним методом
`email_send_backup` с прежней подписью (как у планировщика); флаг «восстановление
запущено» — тот же атрибут экземпляра, что у обработчика восстановления в чате;
замок установки — функцией меток прежнего пути в момент вызова.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from awgbot.agent.backups.live import Live
from awgbot.agent.backups.model import AWAY, HOSTING, WAITING
from awgbot.agent.backups.ops import Backups, Ports
from awgbot.agent.kernel.transit import ServiceError
from awgbot.common import config
from awgbot.domain.services import agentports_reserve

_RESTORE_WHAT = "восстановление"         # действие в отказе ожидания — то же слово, что у сторожа терминала

# письмо с копией по расписанию уходит из такта копий, а строку об отказе почты
# прежде писал планировщик — тем же журналом и словами
_sched_log = logging.getLogger("awgbot.scheduler")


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

    def bot(self, slot):
        got = self._s._wait_bot(slot)
        return str(got.get("username") or "") if isinstance(got, dict) else ""

    def no_bot(self, slot):
        return self._s._wait_no_bot(slot)


class _Reserve:
    def __init__(self, services) -> None:
        self._s = services
        self._r = agentports_reserve.of(services)

    def peer(self):
        db = self._s.db
        return db.reserve_peer() if hasattr(db, "reserve_peer") else None

    def invite_live(self):
        return hasattr(self._s, "reserve_invite_live") and bool(self._s.reserve_invite_live())

    def refuse_if_away(self) -> None:
        _verdict, e = self._r.away_refused()
        if e is not None:
            raise e

    def refusal(self):
        """Тот же отказ, что у `refuse_if_away`, — кодом договора."""
        verdict = self._r.away_guard()
        if verdict.why is None:
            return None
        return {"why": AWAY if verdict.why == "away" else HOSTING, "peer": verdict.peer}

    def refuse_if_waiting(self) -> None:
        got = agentports_reserve.waiting(self._s, _RESTORE_WHAT)
        if got is not None:
            raise ServiceError(got[1])

    def waiting(self):
        """Тот же отказ, что у `refuse_if_waiting`, — кодом договора."""
        got = agentports_reserve.waiting(self._s, _RESTORE_WHAT)
        return None if got is None else {"why": WAITING, "wait": got[0], "peer": self._s.reserve_peer_name()}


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

    def verdict(self, label, *, admin_id_copy, chat, db=None):
        from awgbot.domain.backup import meta
        return meta.accept(label, admin_id_copy=admin_id_copy, chat=chat, db=db, here=self._admins)

    def words(self, verdict):
        from awgbot.domain.backup import meta
        return meta.words(verdict)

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

    def step_refused(self, why, detail, keys=()):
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

    def why(self, text, version):
        return release_why(text, version)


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

    def open_read(self, path):
        return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)


class Host:
    """Файлы хоста для копии и запуск восстановления службой хоста. Без экземпляра:
    запуск восстановления прежний слой зовёт и с класса."""

    def backup_files(self, main, links, pair):
        from awgbot.infra import hostfiles
        return hostfiles.export("backup", main, tuple(links), pair)

    def restore(self, copy, release, version) -> None:
        from awgbot.infra.updates import install
        install.restore(copy, release, version)

    def install_busy(self):
        from awgbot.domain.selfupdate import marks
        return bool(marks.install_busy())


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

    def guest(self):
        return bool(config.GUEST)

    def planned_passed(self):
        from awgbot.common import settings
        from awgbot.runtime import scheduler as pkg            # подменяемое тестами — через пакет, как у планировщика
        return pkg.planned_moment_passed(settings.get_int("app.scheduler.backup_day", 1),
                                         settings.get_int("app.scheduler.backup_hour", 12))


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

    def channel(self):
        return self._s.backup_channel()

    def event_take(self):
        return self._s.backup_event_take()

    def event_paths(self, due):
        return self._s.backup_event_paths(due)

    def event_done(self, at):
        self._s.backup_event_done(at)

    def event_covered(self, made_at):
        if hasattr(self._s, "backup_event_covered"):
            self._s.backup_event_covered(made_at)

    def mail_copy(self, paths, due):
        """Как доставка планировщика: подпись — копии по событию с её отметкой,
        месячной — без (если прежний слой её строит); письмо — прежним методом.
        Не ушло — строка журнала планировщика прежними словами («шлю в Telegram»:
        файл доставит он) и отказ как есть."""
        s = self._s
        if due is not None:
            caption = s.backup_caption(due)
        else:
            caption = s.backup_caption() if hasattr(s, "backup_caption") else ""
        try:
            if caption:
                s.email_send_backup(paths, caption)
            else:
                s.email_send_backup(paths)
        except Exception as e:
            _sched_log.warning("%s: на почту не ушёл, шлю в Telegram: %s", "backup" if due is None else "backup event",
                               e)
            raise

    def mail_now(self, paths):
        return self._s.backup_mail_now(paths)

    def running(self):
        return bool(getattr(self._s, "_restore_running", False))

    def running_set(self, on):
        self._s._restore_running = bool(on)


def release_why(text, version):
    """Код отказа перехода на выпуск копии по словам, которыми его записал план
    выпуска (`domain/fleet/restore.py`), и данные к коду; не узнаны — `None`."""
    from awgbot.agent.backups import model as bm
    from awgbot.domain.notices import fleet as notes_
    fixed = {bm.NOT_RELEASE: notes_.restore_not_release, bm.GITHUB_DOWN: notes_.restore_github_down,
             bm.NO_RELEASE: notes_.restore_no_release, bm.OTHER_DIGEST: notes_.restore_other_digest,
             bm.META_BAD: notes_.restore_meta_bad, bm.FETCH_FAILED: notes_.restore_fetch_failed}
    for code, words in fixed.items():
        if text == words(version):
            return code, {}
    head, _, tail = notes_.restore_up_requires(version, "\x00").partition("\x00")
    tail = tail.partition("\x00")[0]
    if text.startswith(head) and tail and tail in text[len(head):]:
        req = text[len(head):].partition(tail)[0]
        if text == notes_.restore_up_requires(version, req):
            return bm.UP_REQUIRES, {"requires": req}
    for gen in range(64):
        for here in range(64):
            if text == notes_.restore_other_generation(version, gen, here):
                return bm.OTHER_GENERATION, {"generation": gen, "here": here}
    return None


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
