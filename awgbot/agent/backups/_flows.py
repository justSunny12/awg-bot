"""_flows.py — операции договора копий, собранные из тел.

Раздел копий (`state`) — те же чтения, что у экрана раздела: фраза, канал,
строки слотов, кто держит копию, отметка события. Файл копии (`open`) — только
файл с именем копии в каталоге копий, без обхода каталогов. Копия кнопкой,
фраза, осмотр, восстановление и ожидание шлюзов — тела как есть, ответ и отказ —
типами договора.

Восстановление из чата прежний слой ведёт одним обработчиком: «уже запущено»,
отложенная копия, замок установки, выпуск копии, файл на месте восстановления,
запуск, отложенная — прочь. Договор делит его на подготовку и запуск в том же
порядке; флаг «запущено» — тот же флаг процесса, что у обработчика (портом),
подготовленное — память процесса модуля.
"""
from __future__ import annotations

import hashlib
import os
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, cast

from awgbot.agent.backups import _contract, _crypto, _events, _restore, _slots, _spy, _wait
from awgbot.agent.backups._crypto import BackupKeyMissing
from awgbot.agent.backups._ports import SIG_SUFFIX
from awgbot.agent.backups.live import Ready
from awgbot.agent.backups.model import (GUEST, INSTALL_BUSY, LAUNCH, MAIL, NO_FILE, NO_PHRASE, RUNNING, SHORT,
                                        BackupsState, Channel, Inspection, Made, Prepared, RestoreDone, RestoreMerge,
                                        WaitFact)
from awgbot.agent.kernel.transit import ServiceError
from awgbot.common import version as _version
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Fd

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups

COPY_GLOB = "awg-bot-backup-*.tgz.enc"                   # имена копий в каталоге — как у ротации


def failed(why: str) -> NoReturn:
    raise ApiError("failed", {"why": why})


def host_only(m: Backups) -> None:
    """Копии и фраза — дело основы на её хосте: гостевой экземпляр их не ведёт."""
    if m.p.setup.guest():
        failed(GUEST)


def reserve_free(m: Backups) -> None:
    """Те же условия, что у отказа прежнего пути (`_restore.refuse_busy`), — кодом
    договора: мои пользователи у второго сервера или его — у меня (`refusal`), затем
    ожидание правок журнала (`waiting`)."""
    data = m.p.reserve.refusal() or m.p.reserve.waiting()
    if data is not None:
        raise ApiError("failed", dict(data))


# ── раздел копий ─────────────────────────────────────────────────────────────

def state(m: Backups) -> BackupsState:
    due = m.store.get_json(_events.EVENT_KEY, {})
    held = _slots.rekey_busy(m)
    rows = [_contract.slot_row(m.clock, r) for r in _slots.slot_states(m)]
    return BackupsState(encryption=_crypto.encryption_enabled(m), channel=cast(Channel, _events.channel(m)),
                        has_slots=bool(m.p.slots.gateways()), last_month=(_events.month(m).last or "")[:7],
                        slots=[r for r in rows if r is not None],
                        busy=None if held is None else _contract.busy(held),
                        event_at=_contract.moment(m.clock, due.get("at")))


def _copy_path(m: Backups, name: str) -> Path:
    """Файл копии по имени из каталога копий: путь, скрытый файл и чужое имя — «нет
    файла»; файл берётся из перечня каталога, а не по пути из имени."""
    if os.path.basename(name) != name or not fnmatchcase(name, COPY_GLOB):
        failed(NO_FILE)
    folder = m.p.setup.backup_dir()
    path = folder / name
    if path not in m.p.files.glob(folder, COPY_GLOB):
        failed(NO_FILE)
    return path


def open_copy(m: Backups, name: str) -> Fd:
    """Только имя копии из каталога копий (см. `_copy_path`)."""
    path = _copy_path(m, name)
    try:
        return Fd(m.p.files.open_read(path))
    except OSError:
        failed(NO_FILE)


# ── действия администратора ──────────────────────────────────────────────────

def phrase_set(m: Backups, phrase: str) -> None:
    host_only(m)
    try:
        _crypto.phrase_set(m, phrase)
    except ValueError:
        failed(SHORT)


def make(m: Backups) -> Made:
    host_only(m)
    made_at = m.clock.moment()
    try:
        paths = _events.make(m)
    except BackupKeyMissing:
        failed(NO_PHRASE)
    cap = _slots.caption(m, None)
    return _contract.made(paths, made_at, _contract.caption(m.clock, cap, None), cap.partial)


def mail(m: Backups, made_at: str, names: list[str]) -> str:
    """Копия кнопкой — письмом, как прежде кнопка: подпись и письмо — портом прежними
    словами; ушло — ящик в ответ и отметка события закрыта копией (тем же шагом, что
    доставка в чат); отказ почты — её словами, отметка остаётся. Почтой не ушло — в
    чат кнопка файл не шлёт: человек выбрал почту и слышит, почему письма нет."""
    host_only(m)
    paths = [str(_copy_path(m, name)) for name in names]
    said = m.p.hooks.mail_now(paths)
    if said:
        raise ApiError("failed", {"why": MAIL, "detail": said[:1000]})
    acc = m.p.mail.account()
    m.p.hooks.event_covered(made_at)
    return str(getattr(acc, "login", "") or "")[:254]


def make_delivered(m: Backups, made_at: str) -> None:
    """Копия кнопкой дошла до чата: отметка события до её снятия закрыта; месячную
    копию закрывает только `copy_delivered` своего процесса."""
    host_only(m)
    m.p.hooks.event_covered(made_at)


def fingerprint(raw: bytes) -> str:
    """Отпечаток присланного файла — начало sha256: под ним копия отложена и его несёт
    кнопка вопроса."""
    return hashlib.sha256(raw).hexdigest()[:12]


def inspect(m: Backups, blob: Fd, filename: str) -> Inspection:
    """Файл — из дескриптора (он закрывается здесь и при отказе); годится —
    отложен под отпечатком, как его откладывает вопрос прежнего слоя. Гостевому
    экземпляру — отказ до чтения: осмотр кладёт файл вопроса в каталог копий и
    спрашивает выпуск копии на GitHub."""
    with os.fdopen(blob, "rb") as f:
        host_only(m)
        reserve_free(m)                               # пара занята — до расшифровки и выпуска копии
        raw = f.read()
    got = _spy.inspect(m, raw, filename)
    fp = fingerprint(raw)
    created_at = str(got.get("created_at") or "")
    _restore.stash(m, fp, raw, got["plan"], created_at)
    return Inspection(fp=fp, created_at=created_at[:40], plan=_contract.plan(got["plan"]))


# ── восстановление ───────────────────────────────────────────────────────────

def _remove(m: Backups, path: str) -> None:
    try:
        m.p.files.unlink(Path(path))
    except OSError:
        pass


def _remove_release(m: Backups, release: str) -> None:
    """Скачанный выпуск копии — прочь вместе с подписью рядом."""
    _remove(m, release)
    _remove(m, release + SIG_SUFFIX)


def restore_prepare(m: Backups, fp: str) -> Prepared:
    host_only(m)                                      # гостю — до выпуска копии и файла восстановления
    if m.p.hooks.running():
        failed(RUNNING)
    stash = _restore.stashed(m, fp)
    if stash is None:
        failed(NO_FILE)
    if m.p.host.install_busy():
        failed(INSTALL_BUSY)
    reserve_free(m)                                   # до выпуска копии: отказ — словами, а не после остановки
    plan: dict[str, Any] = stash.get("plan") or {}
    m.p.hooks.running_set(True)                       # повтор во время подготовки — «уже запущено»
    try:
        release = _spy.prepare_release(m, plan)
        try:
            path = _restore.prepare_file(m, stash["blob"], plan)
        except BaseException:
            if release:
                _remove_release(m, release)           # скачанный выпуск без запуска — прочь
            raise
        m.live.ready = Ready(fp=fp, path=path, release=release, version=_release_version(plan, release))
    finally:
        m.p.hooks.running_set(False)
    return Prepared(created_at=str(stash.get("created_at") or "")[:40],
                    release=_contract.release_step(plan.get("release")))


def _release_version(plan: dict[str, Any], release: str) -> str:
    """Версия выпуска копии, на который переходит восстановление, — службе хоста
    для журнала: номером версии без «v»; перехода нет или номер не разобрать —
    пусто (не названа: запуск от неё не зависит)."""
    rel = plan.get("release") if release else None
    got = _version.parse(str(rel.get("version") or "")) if isinstance(rel, dict) else None
    return ".".join(map(str, got)) if got else ""


def restore_start(m: Backups, fp: str) -> None:
    host_only(m)
    if m.p.hooks.running():
        failed(RUNNING)
    ready = m.live.ready
    if ready is None or ready.fp != fp or not m.p.files.exists(ready.path):
        failed(NO_FILE)
    m.p.hooks.running_set(True)
    try:
        _restore.launch(m.p.host, ready.path, ready.release, ready.version)
    except Exception as e:                           # noqa: BLE001 — запуск службой хоста: её отказ словами как есть
        m.p.hooks.running_set(False)
        m.live.ready = None
        _restore.unprepare(m, ready.path)             # не запущено: копия с ключами и план не задерживаются
        if ready.release:
            _remove_release(m, ready.release)
        raise ApiError("failed", {"why": LAUNCH, "detail": str(e)[:1000]}) from None
    m.live.ready = None
    _restore.drop(m, fp)


def restore_drop(m: Backups, fp: str) -> None:
    """Отложенная копия — прочь; подготовленная из неё — тоже: файл с ключами на
    месте восстановления, план и скачанный выпуск с подписью не задерживаются."""
    _restore.drop(m, fp)
    ready = m.live.ready
    if ready is None or ready.fp != fp:
        return
    m.live.ready = None
    _restore.unprepare(m, ready.path)
    if ready.release:
        _remove_release(m, ready.release)


def restore_done(m: Backups) -> RestoreDone | None:
    files, data = m.p.files, m.p.setup.data_dir()
    failed_info = _restore.failed_pop(files, data)
    return _contract.restore_done(failed_info, _restore.done_pop(files, data))


# ── ожидание шлюзов после восстановления ─────────────────────────────────────

def wait_start(m: Backups, report: RestoreMerge) -> list[WaitFact]:
    host_only(m)
    try:
        backs = _wait.start(m, _contract.merge_rec(report))
    except ServiceError:
        data = m.p.reserve.refusal()
        if data is None:
            raise
        raise ApiError("failed", dict(data)) from None
    return [_contract.back(m, b) for b in backs]


def wait_hello(m: Backups, slot: int) -> list[WaitFact]:
    got = _wait.hello(m, slot)
    return [] if got is None else [_contract.back(m, got)]


def wait_tick(m: Backups) -> list[WaitFact]:
    late = _wait.tick(m)
    return [] if late is None else [_contract.not_back(m, b, late.empty) for b in late.slots]
