"""starts.py — шаг старта модуля backups: итог восстановления, которое шло вне процесса агента.

Маркеры итога — файлы каталога данных агента: их пишет сценарий восстановления (в базе их хранить
нельзя — база как раз и подменяется), читает этот шаг и убирает. Форма — `model.RestoreFailed` и
`model.RestoreReport` (JSON с полями этих типов): договор «установщик ↔ агент».

- `restore-failed.json` — восстановление (из чата или с терминала) не прошло: событие
  `evt_backup_restore_failed` с кодом причины (`RestoreCode`; пусто — `aborted`) и текстом системы. Его же
  читают такт уборки и сверка запуска (`tell_failed`): при отказе «хост занят» (`busy`) сценарий агента не
  перезапускает — тот жив и узнаёт сам;
- `restore-done.json` — восстановление прошло: событие `evt_backup_restore_done` по итогу слияния и ожидание
  шлюзов (`_wait`); файл следов интерфейса восстановленной копии (`restore-ui.json`, его оставляет сценарий) —
  модулю канала (`channels.telegram.ui_put`), тот отдаст его боту; не отдан (обрыв, отказ канала) — отдаётся на
  следующем старте; итог просит
  развернуть обвязку доступа через шлюзы (`RestoreMerge.provision`) — просьба ложится ключом `restore_provision`,
  её разворачивает такт `backups.restore_provision` после старта (`routing.provision`; выключатель доступа
  остаётся каким был в копии) и снимает ключ по итогу; перезапуск агента до такта просьбу не теряет.

Оба маркера сразу бывают, когда прежнее восстановление доведено по его журналу перед новым: они говорятся в
порядке записи (время изменения файла), иначе отказ нового запуска встал бы перед итогом прежнего.

Событие о маркере, просьба развернуть обвязку и ожидание шлюзов ложатся одной транзакцией вместе с отметкой «этот
маркер сказан» (ключ `restore_told`: имя маркера → его отпечаток по байтам и времени записи); маркер убирается после
фиксации. Обрыв до фиксации — маркер скажется заново; обрыв между фиксацией и снятием — следующее чтение по отметке
событие не повторит, только уберёт маркер и отметку. Чтения каналов слотов — до транзакции. Отказ записи события оставляет
маркер следующему чтению, а не теряет итог; маркер, который не убрался, откатывает событие — иначе каждое
следующее чтение сказало бы его ещё раз.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Final, Mapping, get_args

from awgbot.agent.backups import _files, _wait
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.model import LostDevice, RestoreCode, RestoreMerge, SlotPlan
from awgbot.agent.backups.store import PROVISION, TOLD
from awgbot.agent.kernel.host import HostRefused, unsettled
from awgbot.agent.kernel.wiring import Start
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Fd, OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.backups")

DONE: Final = "restore-done.json"
FAILED: Final = "restore-failed.json"
UI: Final = "restore-ui.json"
ABORTED: Final = "aborted"
_CODES: Final = frozenset(get_args(RestoreCode))
_CASES: Final = frozenset(("same", "rekeyed", "device", "twin", "removed", "restored", "added", "unread"))
_LINES: Final = frozenset(("same", "clean", "unreadable", "foreign"))
_FINAL: Final = frozenset(("limit", "invalid"))   # отказы канала следам, которые повтор не пройдёт


def _parsed(raw: bytes) -> dict[str, Any] | None:
    try:
        got = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def _mark(path: Path, raw: bytes) -> str:
    """Отпечаток маркера: байты и время записи — тот же текст нового маркера отметкой прежнего не прикроется."""
    return hashlib.sha256(raw + str(_written(path) or 0).encode()).hexdigest()[:16]


def _take(ctx: Ctx, path: Path, say: Callable[[dict[str, Any] | None], None], raw: bytes | None = None) -> bool:
    """Маркер — прочитать (`raw` — уже прочитан вызывающим), сказать (`say`, его записи — в транзакции) вместе с
    отметкой «сказан» и после фиксации убрать; не JSON-объект — `say(None)` и тоже прочь. Отметка уже стоит (обрыв
    после фиксации) — не сказать снова, только убрать. Ответ — маркер убран; нет маркера или он не убрался — `False`."""
    if raw is None:
        try:
            raw = _files.read(path)
        except OSError:
            return False
    mark = _mark(path, raw)
    if ctx.store.get_json(TOLD).get(path.name) != mark:
        with ctx.store.tx(immediate=True):
            say(_parsed(raw))
            told = ctx.store.get_json(TOLD)
            told[path.name] = mark
            ctx.store.put_json(TOLD, told)
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        log.warning("маркер восстановления %s сказан, но не убран — уберу при следующем чтении: %s", path.name, e)
        return False
    with ctx.store.tx(immediate=True):
        told = ctx.store.get_json(TOLD)
        told.pop(path.name, None)
        ctx.store.put_json(TOLD, told or None)
    return True


def _text(v: object, limit: int) -> str:
    return "" if v is None else str(v)[:limit]


def merge_of(d: object) -> RestoreMerge | None:
    if not isinstance(d, dict) or d.get("line") not in _LINES:
        return None
    slots = [SlotPlan(slot=int(s["slot"]), case=s["case"], name=_text(s.get("name"), 64), label=_text(s.get("label"), 32),
                      link_if=_text(s.get("link_if"), 15))
             for s in d.get("slots") or [] if isinstance(s, dict) and s.get("case") in _CASES
             and isinstance(s.get("slot"), int) and 1 <= s["slot"] <= 64]
    lost = [LostDevice(device=_text(x.get("device"), 64), profile=_text(x.get("profile"), 64),
                       address=_text(x.get("address"), 43)) for x in d.get("lost") or [] if isinstance(x, dict)]
    blocked = [Addr4(a) for a in d.get("blocked") or [] if isinstance(a, str)]
    return RestoreMerge(line=d["line"], empty=bool(d.get("empty")), created_at=_text(d.get("created_at"), 40),
                        slots=slots, lost=lost, expired=int(d.get("expired") or 0), blocked=blocked,
                        provision=d.get("provision") is True,
                        windows=[_text(w, 15) for w in d.get("windows") or [] if isinstance(w, str)])


def _written(path: Path) -> int | None:
    """Время изменения маркера (нс) — только для порядка между маркерами; нет файла — `None`."""
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def provision(ctx: Ctx) -> None:
    """Такт после старта: итог восстановления просил развернуть обвязку доступа через шлюзы — развёртывание
    принимает операция модуля маршрутов (`routing.provision`). Принято — просьба снимается: дальше «разворачивается»
    говорит запись модуля маршрутов, а исход развёртывания — его событие. Развёртывание уже идёт (`busy`) — строка
    журнала, просьба снимается. Отказ операции или окончательный отказ входа службы хоста — строка журнала (обвязку
    развернёт администратор из чата), просьба снимается. Исход не узнан (`unsettled`: службы хоста нет, она занята,
    ответ на запуск не пришёл) и отказ базы — сбой хода: просьба стоит, ход повторит планировщик, и повтор ответит
    `busy`, если запуск всё же принят."""
    if ctx.routing is None or ctx.store.get(PROVISION) != "1":
        return
    try:
        ctx.routing.provision()
    except ApiError as e:
        if e.name == "busy":                           # принятое развёртывание идёт: исход скажет модуль маршрутов
            log.info("обвязка доступа через шлюзы после восстановления уже разворачивается: %s", e.data.get("why") or "")
        else:
            log.warning("обвязка доступа через шлюзы после восстановления не развёрнута: %s %s", e.name,
                        e.data.get("why") or "")
    except HostRefused as e:
        if unsettled(e.refusal):    # не итог: просьба стоит, ход повторит планировщик
            raise
        log.warning("обвязка доступа через шлюзы после восстановления не развёрнута: %s", e)
    with ctx.store.tx(immediate=True):
        ctx.store.drop(PROVISION)


def _say_failed(ctx: Ctx, failed: Mapping[str, Any] | None) -> None:
    if failed is None:
        return
    code = str(failed.get("code") or "")
    fields: dict[str, Any] = {"reason": code if code in _CODES and code else ABORTED}
    detail = sys_text(str(failed.get("detail") or ""), OS_TEXT_MAX)
    if detail:
        fields["os"] = detail
    ctx.events.emit(ev.evt_backup_restore_failed, "", fields)


def tell_failed(ctx: Ctx) -> None:
    """Маркер отказа восстановления — событием, маркер убран; нет — ничего. Лежит и маркер итога — оба скажет
    шаг старта в порядке записи (сценарий, записавший итог, перезапускает агента). Вызывающий держит
    `Live.restoring`: такт и сверка запуска разом не скажут отказ дважды."""
    data = ctx.paths.data
    if (data / DONE).exists():
        return
    _take(ctx, data / FAILED, lambda got: _say_failed(ctx, got))


def _profile_ids(d: Mapping[str, Any]) -> list[int]:
    """Номера профилей не вставших устройств — их кладёт итог слияния рядом с именем (`profile_id`)."""
    return [int(x.get("profile_id") or 0) for x in d.get("lost") or [] if isinstance(x, dict)]


class Steps:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx = ctx

    def starts(self) -> tuple[Start, ...]:
        return (Start("backups.restore_done", self.restore_done),)

    def restore_done(self) -> None:
        data = self._ctx.paths.data
        found = [(at, p) for p in (data / FAILED, data / DONE) if (at := _written(p)) is not None]
        for _at, path in sorted(found, key=lambda x: x[0]):          # равные — отказ первым, как прежде
            if path.name == FAILED:
                _take(self._ctx, path, lambda got: _say_failed(self._ctx, got))
            else:
                self._done(path)
        self._ui()                                     # и следы, не отданные прежним процессом

    def _done(self, path: Path) -> None:
        ctx = self._ctx
        try:
            raw = _files.read(path)
        except OSError:
            return
        done = _parsed(raw)
        merge = merge_of(done.get("merge")) if done is not None else None
        ahead: _wait.Ahead | None = None
        if merge is not None:
            try:
                ahead = _wait.ahead(ctx, merge)
            except ApiError as e:
                log.warning("ожидание шлюзов после восстановления не начато: %s", e.data.get("why") or e.name)

        def say(_got: dict[str, Any] | None) -> None:  # событие, просьба развернуть и ожидание — с маркером
            if done is None:
                return
            self._report(done, merge)
            if merge is not None and merge.provision:
                ctx.store.put(PROVISION, "1")
            if merge is not None and ahead is not None:
                _wait.put(ctx, merge, ahead)

        _take(ctx, path, say, raw)

    def _report(self, done: Mapping[str, Any], merge: RestoreMerge | None) -> None:
        ctx = self._ctx
        created = str(done.get("created_at") or "")
        try:
            at = ctx.clock.moment(ctx.clock.parse(created))
        except ValueError:
            at = ctx.clock.moment()
        raw = done.get("merge") if isinstance(done.get("merge"), dict) else {}
        ids = _profile_ids(raw) if isinstance(raw, dict) else []
        lost = list(merge.lost) if merge is not None else []
        pairs = [(d, ids[i] if i < len(ids) else 0) for i, d in enumerate(lost)]
        shown = [(d, pid) for d, pid in pairs if pid >= 1]
        slots = list(merge.slots) if merge is not None else []
        ctx.events.emit(ev.evt_backup_restore_done, "", {
            "at": at, "gateways": [{"id": s.slot, "name": s.name} for s in slots], "labels": [s.label for s in slots],
            "cases": [s.case for s in slots], "lost_devices": [d.device for d, _ in shown],
            "lost_profiles": [{"id": pid, "name": d.profile} for d, pid in shown],
            "lost_addresses": [d.address.split("/")[0] for d, _ in shown]})       # адрес устройства — без «/32»

    def _ui(self) -> None:
        ctx = self._ctx
        path = ctx.paths.data / UI
        if not path.exists():
            return
        try:
            fd = _files.open_read(path)
        except OSError as e:
            log.warning("следы интерфейса восстановленной копии не прочитаны: %s", e)
            return
        try:
            ctx.telegram.ui_put(Fd(fd))                 # дескриптор закрывает принявший
        except ApiError as e:
            if e.name not in _FINAL:
                log.warning("следы интерфейса восстановленной копии не переданы, повтор на следующем старте: %s",
                            e.data.get("why") or e.name)
                return
            # повтором не пройдёт (часть больше предела и т. п.): файл с данными копии не лежит бессрочно
            log.warning("следы интерфейса восстановленной копии не приняты, файл убран: %s %s", e.name,
                        e.data.get("why") or "")
        _files.remove(path)


__all__ = ["DONE", "FAILED", "Steps", "UI", "merge_of", "provision", "tell_failed"]
