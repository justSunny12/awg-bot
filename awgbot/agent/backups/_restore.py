"""_restore.py — отложенная копия под отпечатком, подготовка и запуск восстановления, уборка.

Присланная копия ждёт ответа человека на диске шифрованной, а не в памяти диалога: любой сброс диалога
стирал бы её, и кнопка отвечала бы «нет файла». Каталог — `restore/` в каталоге копий (0700): файл
`pending-<отпечаток>.bin` (0600) и рядом его план с моментом, когда копию отложили. Срок — час, одна за
раз: новая вытесняет прежнюю (её вопрос уже помечен «не актуально»).

Отложенная копия лежит не под фразой, которой её прислали, а под одноразовым ключом (`_crypto`, режим
'K'; ключ — в файле плана отложенной): фраза из терминала нигде не хранится, а фраза базы между
осмотром и запуском может смениться. Запуск перешифровывает копию ещё одним свежим ключом: копия — на
место восстановления (`restore-pending.tgz.enc` прямо в каталоге копий, 0600) и рядом план, который
человек видел в вопросе, с этим ключом (`restore-pending.plan.json`, 0600, ключ — `PLAN_KEY`, base64).
Сценарий восстановления расшифровывает копию ключом плана: фраза процесс агента не покидает ни в каком
виде. После остановки службы слияние сверит план с текущим. Затем служба хоста ставит сценарий
восстановления установленным кодом (`update.restore`) вне процесса агента и называет его юнит. Не
принят — подготовленное и отложенная копия убираются этим же вызовом: файл с ключами на диске не
задерживается. Осиротевшее подготовленное (процесс оборвался между подготовкой и запуском) убирает такт
`backups.sweep`; он же убирает сироты старше часа с открытым содержимым — снимок базы копии с его спутниками
(`.snap-*.db*`),
недописанный файл (`.tmp-*`) и каталог плана осмотра (`plan-*` в `restore/`, там открытая база копии).

Занятость хоста — не отказ копии и не отказ службы хоста: перед запуском агент спрашивает службу хоста
(`update.state` через `updates.install`), и идёт установка или задание — отказ `busy{why: update | job}` до
подготовки, служба хоста не тронута. Та же занятость в ответе самого запуска (гонка с проверкой) — тот же отказ:
подготовленное убирается, отложенная копия остаётся — повтор той же кнопкой, без повторной присылки файла.

Признак «идёт» (`Live.running`), пока вызов запуска идёт, — повтор отвечает `busy{why: running}`, служба хоста о
занятости не спрошена. Вызов вернулся (`Live.launched`) — запуск принят или исход не узнан (служба хоста не
ответила в срок или недоступна: юнит мог встать — подготовленное и отложенная копия не убираются), — дальше
признак судит факт: он живёт, пока занят установщик (замок установки держит и сценарий восстановления).
Сценарий, дошедший до остановки частей, сам остановит и поднимет агента — новый процесс начнёт без признака.
Не занят, а агент жив — сценарий до остановки частей не дошёл (или запуска не было): следующее обращение
(`ready`, `restore`, такт уборки) снимает признак, убирает подготовленное и говорит маркер отказа — при отказе
«хост занят» (`busy`) сценарий агента не перезапускает. Занятость не узнать — признак остаётся.

Отказ от отложенной копии (`revoke`) помнится в памяти процесса до `STASH_TTL`: осмотр того же файла,
начатый раньше отказа (ждал замка осмотров или расшифровки), копию уже не откладывает — человек,
бросивший команду, не оставляет на диске копию с ключами. Осмотр, начатый после отказа, откладывает её
как обычно.
"""
from __future__ import annotations

import base64
import binascii
import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, NoReturn

from nacl.exceptions import CryptoError

from awgbot.agent.backups import _crypto, _files, starts
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.model import LAUNCH, NO_FILE, RUNNING, RestoreReady
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.host.errors import host_part
from awgbot.proto.errors import ApiError

STASH_DIR: Final = "restore"
STASH_TTL: Final = 3600
PENDING: Final = "restore-pending.tgz.enc"
PLAN: Final = "restore-pending.plan.json"
PREPARED_AT: Final = "prepared_at"         # момент подготовки в файле плана — такту уборки
PLAN_KEY: Final = "copy_key"               # одноразовый ключ подготовленной копии в файле плана, base64
_STASH_KEY: Final = "key"                  # одноразовый ключ отложенной копии в её файле плана, base64
ORPHAN_S: Final = 3600
UNSURE: Final = frozenset({"timeout", "unavailable"})   # коды отказа службы хоста, после которых юнит мог встать
UPDATE: Final = "update"                   # хост занят: идёт установка (замок установки)
JOB: Final = "job"                         # хост занят: идёт задание службы хоста
PLAN_DIR: Final = "plan-"                  # временный каталог плана осмотра в `restore/` (открытая база копии)
# сироты с открытым содержимым в каталоге копий и в `restore/`: снимок базы для копии, недописанный файл
_ORPHANS: Final = (".snap-*.db*", ".tmp-*")      # у снимка — и спутники журнала


def failed(why: str, **data: Any) -> NoReturn:
    raise ApiError("failed", {"why": why, **data})


@dataclass(frozen=True)
class Stashed:
    blob: bytes                            # копия под одноразовым ключом `key`
    key: bytes
    plan: dict[str, Any]
    created_at: str


def _b64(key: bytes) -> str:
    return base64.b64encode(key).decode("ascii")


def _unb64(raw: object) -> bytes | None:
    try:
        return base64.b64decode(str(raw), validate=True) if raw else None
    except (binascii.Error, ValueError):
        return None


def _dir(ctx: Ctx) -> Path:
    return ctx.paths.copies / STASH_DIR


def plan_dir(ctx: Ctx) -> Path:
    """Каталог отложенных копий (0700) — в нём и временный каталог плана осмотра."""
    d = _dir(ctx)
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _paths(ctx: Ctx, fp: str) -> tuple[Path, Path]:
    d = _dir(ctx)
    return d / f"pending-{fp}.bin", d / f"pending-{fp}.json"


def begun(ctx: Ctx) -> int:
    """Отметка начала осмотра — до ожидания замка осмотров: отказ от копии после неё копию не отложит."""
    with ctx.live.restoring:
        ctx.live.seq += 1
        return ctx.live.seq


def revoke(ctx: Ctx, fp: str) -> None:
    """Отказ от отложенной копии: она убирается, а осмотр того же файла, начатый раньше, её не отложит."""
    with ctx.live.restoring:
        ctx.live.seq += 1
        now = ctx.monotonic()
        live = ctx.live.revoked
        for old in [k for k, (_n, at) in live.items() if now - at > STASH_TTL]:
            del live[old]
        if fp:
            live[fp] = (ctx.live.seq, now)
    drop(ctx, fp)


def _revoked(ctx: Ctx, fp: str, since: int) -> bool:
    got = ctx.live.revoked.get(fp)
    return got is not None and got[0] > since and ctx.monotonic() - got[1] <= STASH_TTL


def stash(ctx: Ctx, fp: str, plain: bytes, plan: dict[str, Any], created_at: str, *, since: int) -> None:
    """Отложить расшифрованную копию `plain` под отпечатком — под свежим одноразовым ключом; прежние —
    прочь. От копии отказались после начала осмотра (`since` — его отметка `begun`) — не откладывается."""
    d = _dir(ctx)
    key = _crypto.new_key()
    sealed = _crypto.seal(plain, key)
    meta = {"plan": plan, "created_at": created_at, "at": ctx.clock.moment(), _STASH_KEY: _b64(key)}
    with ctx.live.restoring:                               # одна за раз: два осмотра разом не оставят двух
        if _revoked(ctx, fp, since):
            return
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        keep = {p.name for p in _paths(ctx, fp)}
        for old in d.glob("pending-*"):
            if old.name not in keep:
                _files.remove(old)
        bin_p, meta_p = _paths(ctx, fp)
        _files.write_private(bin_p, sealed)
        _files.write_private(meta_p, json.dumps(meta, ensure_ascii=False).encode("utf-8"))


def _expired(ctx: Ctx, at: object) -> bool:
    try:
        return ctx.clock.now().timestamp() - ctx.clock.parse(str(at)).timestamp() > STASH_TTL
    except ValueError:
        return True


def _meta(ctx: Ctx, fp: str) -> dict[str, Any] | None:
    """План отложенной копии по отпечатку; нет или срок вышел (тогда она убирается) — `None`."""
    try:
        meta = json.loads(_files.read(_paths(ctx, fp)[1]).decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    if _expired(ctx, meta.get("at")):
        drop(ctx, fp)
        return None
    return meta


def present(ctx: Ctx, fp: str) -> bool:
    """Отложена ли копия под отпечатком — без чтения самой копии (кнопке хватает факта)."""
    return bool(fp) and _meta(ctx, fp) is not None and _paths(ctx, fp)[0].is_file()


def stashed(ctx: Ctx, fp: str) -> Stashed | None:
    """Отложенная копия по отпечатку; нет или срок вышел (тогда она убирается) — `None`."""
    if not fp:
        return None
    meta = _meta(ctx, fp)
    if meta is None:
        return None
    try:
        blob = _files.read(_paths(ctx, fp)[0])
    except OSError:
        return None
    key = _unb64(meta.get(_STASH_KEY))
    if key is None:
        return None
    plan = meta.get("plan")
    return Stashed(blob, key, plan if isinstance(plan, dict) else {}, str(meta.get("created_at") or ""))


def drop(ctx: Ctx, fp: str) -> None:
    for p in _paths(ctx, fp):
        _files.remove(p)


def _prepare(ctx: Ctx, fp: str, got: Stashed) -> Path:
    """Отложенная копия — на место восстановления под новым одноразовым ключом, ключ — в план рядом.
    Отложенная не расшифровалась своим ключом (файл испорчен на диске) — она убирается: `no_file`."""
    try:
        plain = _crypto.unseal(got.blob, got.key)
    except (CryptoError, _crypto.NotCopy):
        drop(ctx, fp)
        failed(NO_FILE)
    key = _crypto.new_key()
    folder = ctx.paths.copies
    dst = folder / PENDING
    _files.write_private(dst, _crypto.seal(plain, key))
    plan = {**got.plan, PREPARED_AT: ctx.clock.moment(), PLAN_KEY: _b64(key)}
    _files.write_private(folder / PLAN, json.dumps(plan, ensure_ascii=False).encode("utf-8"))
    return dst


def _unprepare(ctx: Ctx) -> None:
    _files.remove(ctx.paths.copies / PENDING)
    _files.remove(ctx.paths.copies / PLAN)


def _installing(ctx: Ctx) -> bool:
    return ctx.host.installing()        # сверке нужна только занятость: одно обращение к службе хоста


def _occupied(ctx: Ctx) -> str:
    """Чем занят хост: `update` — идёт ход обновления парка или установка (раньше задания: замок установки держит и
    сценарий восстановления), `job` — задание службы хоста, пусто — свободен; не узнать — отказ службы хоста. Ход — и
    между установками: сервер уже на новой версии и ждёт шлюзы, а откат вернул бы снимок данных, снятый до
    восстановления, — восстановленное пропало бы молча."""
    if ctx.updates.running():
        return UPDATE
    got = ctx.updates.install()
    return UPDATE if got.busy else JOB if got.jobs else ""


def _settled(ctx: Ctx) -> bool:
    """Вызов запуска вернулся, а установщик не занят: сценарий до остановки частей не дошёл — признак снят,
    подготовленное убрано, маркер отказа сказан. Пока вызов идёт — `False` без вопроса службе хоста. Замок
    `restoring` держит вызывающий; не узнать занятость — отказ службы хоста, признак остаётся."""
    if not (ctx.live.running and ctx.live.launched) or _installing(ctx):
        return False
    ctx.live.launched = ctx.live.running = False
    _unprepare(ctx)
    starts.tell_failed(ctx)
    return True


def ready(ctx: Ctx, fp: str) -> RestoreReady:
    """Флаг «запущено», отложенная копия, занятость хоста (ход парка, установка или задание) — последняя спрашивается, только
    когда первые два пропускают (тем же порядком и той же проверкой, что у запуска)."""
    if ctx.live.launched:
        with ctx.live.restoring:
            _settled(ctx)
    running = ctx.live.running
    file = not running and present(ctx, fp)
    return RestoreReady(running=running, file=file, busy=file and bool(_occupied(ctx)))


def restore(ctx: Ctx, fp: str) -> str:
    """Запуск; ответ — имя юнита сценария восстановления, как его назвала служба хоста."""
    with ctx.live.restoring:                               # два нажатия разом — один запуск
        if ctx.live.running and not _settled(ctx):
            raise ApiError("busy", {"why": RUNNING})        # временное: под ключом вызова не хранится
        ctx.live.running = True                            # повтор во время подготовки — «уже запущено»
    prepared = False
    try:                                                   # признак снимает только поставивший его вызов
        got = stashed(ctx, fp)
        if got is None:
            failed(NO_FILE)
        why = _occupied(ctx)
        if why:
            raise ApiError("busy", {"why": JOB if why == JOB else UPDATE})     # ничего не начато: копия ждёт повтора
        prepared = True
        path = _prepare(ctx, fp, got)
        try:
            unit = ctx.host.restore(str(path))
        except HostRefused as e:
            if e.refusal.code == "busy":                   # гонка с проверкой: подготовленное уберёт общий отказ ниже
                raise ApiError("busy", {"why": JOB if e.refusal.why == JOB else UPDATE}) from None
            if e.refusal.code in UNSURE:                   # юнит мог встать: ничего не убираем
                ctx.live.launched = True
            else:
                _unprepare(ctx)
                drop(ctx, fp)
            failed(LAUNCH, host=host_part(e.refusal))
    except BaseException:
        if not ctx.live.launched:
            ctx.live.running = False
            if prepared:
                _unprepare(ctx)
        raise
    ctx.live.launched = True                               # принят: дальше признак судит занятость установщика
    drop(ctx, fp)                                          # запущено: службы остановит сценарий
    return unit


def sweep(ctx: Ctx) -> None:
    """Отложенные копии, чей срок вышел, и подготовленное без запуска старше часа — прочь; запуск, чей вызов
    вернулся, — сверка с установщиком; маркер отказа — событием (отказ с терминала агента не перезапускает);
    сироты с открытым содержимым старше часа — прочь."""
    _orphans(ctx)
    d = _dir(ctx)
    for meta_p in d.glob("pending-*.json") if d.exists() else ():
        fp = meta_p.stem[len("pending-"):]
        try:
            meta = json.loads(_files.read(meta_p).decode("utf-8"))
        except (OSError, ValueError):
            meta = {}
        if _expired(ctx, meta.get("at") if isinstance(meta, dict) else None):
            drop(ctx, fp)
    for orphan in d.glob("pending-*.bin") if d.exists() else ():
        if not orphan.with_suffix(".json").exists():
            _files.remove(orphan)
    with ctx.live.restoring:
        if ctx.live.launched:                              # подготовленное запуска убирает только сверка
            try:
                _settled(ctx)
            except HostRefused:
                pass                                       # не узнать — до следующего такта
        starts.tell_failed(ctx)
        # под замком: нажатие между проверкой признака и уборкой подготовило бы свежую копию, а такт убрал бы её
        # по плану прежней
        if not ctx.live.running and _prepared_old(ctx):
            _unprepare(ctx)


def _orphans(ctx: Ctx) -> None:
    """Сироты процесса, убитого посреди копии или осмотра, — по времени изменения на диске старше `ORPHAN_S`:
    моложе — может быть, их пишет идущая копия или осмотр."""
    now = time.time()                                  # время изменения файла — часы диска, не часы процесса
    found: list[Path] = []
    for folder, globs in ((ctx.paths.copies, _ORPHANS), (_dir(ctx), _ORPHANS + (PLAN_DIR + "*",))):
        if folder.is_dir():
            found += [p for g in globs for p in folder.glob(g)]
    for p in found:
        if (_files.age(p, now) or 0.0) <= ORPHAN_S:
            continue
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        else:
            _files.remove(p)


def _prepared_old(ctx: Ctx) -> bool:
    """Подготовленное лежит дольше `ORPHAN_S`."""
    pending = ctx.paths.copies / PENDING
    if not pending.exists():
        return False
    try:
        at = json.loads(_files.read(ctx.paths.copies / PLAN).decode("utf-8")).get(PREPARED_AT)
        return ctx.clock.now().timestamp() - ctx.clock.parse(str(at)).timestamp() > ORPHAN_S
    except (OSError, ValueError, AttributeError):
        return (_files.age(pending, time.time()) or 0.0) > ORPHAN_S


__all__ = ["PENDING", "PLAN", "PLAN_DIR", "PLAN_KEY", "STASH_TTL", "UNSURE", "Stashed", "begun", "drop", "failed",
           "plan_dir", "present", "ready", "restore", "revoke", "stash", "stashed", "sweep"]
