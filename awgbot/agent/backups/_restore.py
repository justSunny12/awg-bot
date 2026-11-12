"""
_restore.py — копии (см. __init__): копия из чата — на диск шифрованной
(restore-pending.tgz.enc, 0600: `awg-bot restore` расшифрует её фразой из базы
во временный каталог операции и удалит при любом исходе), запуск `awg-bot
restore` службой хоста вне групп процессов частей и маркер его итога.

Файл вопроса «♻️ Восстановить?» — на диске, а не в данных диалога FSM: любой
state.clear() (другой диалог, /start) стирал бы его, и кнопка отвечала «нет
файла». В FSM и кнопке — только отпечаток; срок — час, один вопрос за раз;
каталог — каталог копий/restore (рядом с restore-pending, те же права).

Маркеры итога — файлы каталога данных: в БД их хранить нельзя, БД как раз и
подменяется. Чтения маркеров и запуск — без экземпляра модуля: прежний слой
зовёт их и с класса.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from awgbot.agent.backups._ports import Files, Host

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups

RESTORE_PENDING = "restore-pending.tgz.enc"
RESTORE_DONE = "restore-done.json"
RESTORE_PLAN = "restore-pending.plan.json"
RESTORE_STASH_DIR = "restore"
RESTORE_STASH_TTL = 3600
RESTORE_FAILED = "restore-failed.json"
RESTORE_PRUNE = ".restore-prune"


def stash_dir(backup_dir: Path) -> Path:
    return backup_dir / RESTORE_STASH_DIR


def stash(m: Backups, fp: str, blob: bytes, plan: dict[str, Any] | None, created_at: str) -> None:
    """Отложить файл вопроса под отпечатком (0600); прежние вопросы — прочь:
    их сообщения уже помечены «не актуально»."""
    f = m.p.files
    d = stash_dir(m.p.setup.backup_dir())
    f.mkdir(d, mode=0o700)
    for old in f.glob(d, "pending-*"):
        if old.name not in (f"pending-{fp}.bin", f"pending-{fp}.json"):
            try:
                f.unlink(old)
            except OSError:
                pass
    f.write_new(d / f"pending-{fp}.bin", blob)
    meta = {"plan": plan or {}, "created_at": created_at}
    f.write_new(d / f"pending-{fp}.json", json.dumps(meta, ensure_ascii=False).encode("utf-8"))


def stashed(m: Backups, fp: str) -> dict[str, Any] | None:
    """Отложенный файл по отпечатку: {blob, plan, created_at}; нет или старше
    часа (тогда он удаляется) — None."""
    if not fp:
        return None
    f = m.p.files
    d = stash_dir(m.p.setup.backup_dir())
    bin_p, meta_p = d / f"pending-{fp}.bin", d / f"pending-{fp}.json"
    try:
        if time.time() - f.mtime(bin_p) > RESTORE_STASH_TTL:
            drop(m, fp)
            return None
        blob = f.read(bin_p)
        meta = json.loads(f.read_text(meta_p))
    except (OSError, ValueError):
        return None
    return {"blob": blob, "plan": meta.get("plan") or {}, "created_at": str(meta.get("created_at") or "")}


def drop(m: Backups, fp: str) -> None:
    d = stash_dir(m.p.setup.backup_dir())
    for p in (d / f"pending-{fp}.bin", d / f"pending-{fp}.json"):
        try:
            m.p.files.unlink(p)
        except OSError:
            pass


def refuse_busy(m: Backups) -> None:
    """Пара занята пользователями — восстановление из чата не начинается: мои
    пользователи у второго сервера, его — у меня или ждём правки журнала. Отказ
    словами резерва (`ServiceError`) — до осмотра копии и до подготовки, а не
    после остановки службы: сторож `awg-bot restore` проверяет то же последним
    перед остановкой, но это уже после «восстанавливаю» в чате."""
    m.p.reserve.refuse_if_away()
    m.p.reserve.refuse_if_waiting()


def unprepare(m: Backups, path: str) -> None:
    """Подготовленное, но не запущенное — прочь: файл с ключами на месте
    восстановления и план рядом с ним (их кладёт `prepare_file`)."""
    for p in (Path(path), m.p.setup.backup_dir() / RESTORE_PLAN):
        try:
            m.p.files.unlink(p)
        except OSError:
            pass


def prepare_file(m: Backups, blob: bytes, plan: dict[str, Any] | None = None) -> str:
    """Шифрованный файл из чата — на диск, откуда его возьмёт awg-bot
    restore, и рядом — план из вопроса: после остановки сервиса слияние
    сверит его с текущим. Открытого содержимого вне временного каталога
    операции нет."""
    f = m.p.files
    folder = m.p.setup.backup_dir()
    f.mkdir(folder)
    dst = folder / RESTORE_PENDING
    f.write_new(dst, blob)
    f.chmod(dst, 0o600)
    plan_path = folder / RESTORE_PLAN
    if plan:
        f.write_text(plan_path, json.dumps(plan, ensure_ascii=False))
    elif f.exists(plan_path):
        f.unlink(plan_path)
    return str(dst)


def prepare_release(m: Backups, plan: dict[str, Any] | None) -> str:
    """Версия бэкапа другая — выпуск бэкапа с GitHub до запуска restore
    (sha256 = digest метки): путь к архиву; та же версия — пусто. Сеть или
    sha256 — ошибка обновлений (кнопку можно нажать снова)."""
    rel = (plan or {}).get("release") or {}
    if not rel or rel.get("kind") in ("", m.p.release.same()):
        return ""
    label = {"version": rel.get("version"), "digest": rel.get("digest")}
    cache = m.p.release.meta_cache()
    full = m.p.release.plan(label, meta_cache=cache,     # тот же выпуск, свежий ответ GitHub
                            installed_release=bool(m.p.label.installed_digest()))
    if full["error"]:
        m.p.release.refuse(full["error"])
    return m.p.release.fetch(full)


def launch(host: Host, path: str, release: str = "", version: str = "") -> None:
    """awg-bot restore --yes — ВНЕ групп процессов частей: он остановит сервис,
    подменит БД/конфиги и запустит бота заново; итог доложит новый процесс
    по маркеру restore-done.json. Ставит его служба хоста: установленный
    скрипт и аргументы — её, отсюда — только файлы. release — выпуск бэкапа,
    уже скачанный: переход на него до слияния; version — его версия."""
    host.restore(path, release, version)


def done_pending(files: Files, data_dir: Path) -> bool:
    """Этот старт — первый после восстановления (маркер) или после отката
    прерванного (метка prune): DROP, наложенные restore по собранной базе,
    сверка снимет лишние. Метка отката — одноразовая."""
    prune = data_dir / RESTORE_PRUNE
    flagged = files.exists(prune)
    if flagged:
        try:
            files.unlink(prune)
        except OSError:
            pass
    return flagged or files.exists(data_dir / RESTORE_DONE)


def failed_pop(files: Files, data_dir: Path) -> dict[str, Any]:
    """Отказ восстановления из чата (пишет awg-bot restore): {"failed",
    "code" — код причины (у маркера прежнего вида его нет), "release" — выпуск
    бэкапа, на который не перешли, "from" — версия, которая работает}; нет —
    пусто."""
    p = data_dir / RESTORE_FAILED
    d: Any
    try:
        d = json.loads(files.read_text(p))
    except (OSError, ValueError):
        d = None
    try:
        files.unlink(p)
    except OSError:
        pass
    return d if isinstance(d, dict) else {}


def done_pop(files: Files, data_dir: Path) -> Any:
    """Маркер завершённого восстановления (пишет awg-bot restore) — прочитать
    и убрать."""
    p = data_dir / RESTORE_DONE
    try:
        d = json.loads(files.read_text(p))
    except (OSError, ValueError):
        return None
    try:
        files.unlink(p)
    except OSError:
        pass
    return d
