"""starts.py — шаг старта модуля backups: итог восстановления, которое шло вне процесса агента.

Маркеры итога — файлы каталога данных агента: их пишет сценарий восстановления (в базе их хранить
нельзя — база как раз и подменяется), читает этот шаг и убирает. Форма — `model.RestoreFailed` и
`model.RestoreReport` (JSON с полями этих типов): договор «установщик ↔ агент».

- `restore-failed.json` — восстановление (из чата или с терминала) не прошло: событие
  `evt_backup_restore_failed` с кодом причины (`RestoreCode`; пусто — `aborted`) и текстом системы. Его же
  читают такт уборки и сверка запуска (`tell_failed`): при отказе «хост занят» (`busy`) сценарий агента не
  перезапускает — тот жив и узнаёт сам;
- `restore-done.json` — восстановление прошло: событие `evt_backup_restore_done` по итогу слияния, затем
  ожидание шлюзов (`_wait.start`); файл следов интерфейса восстановленной копии (`restore-ui.json`,
  его оставляет сценарий) — модулю канала (`channels.telegram.ui_put`), тот отдаст его боту; итог просит
  развернуть обвязку доступа через шлюзы (`RestoreMerge.provision`) — просьба ложится ключом `restore_provision`,
  её разворачивает такт `backups.restore_provision` после старта (`routing.provision`; выключатель доступа
  остаётся каким был в копии) и снимает ключ по итогу; перезапуск агента до такта просьбу не теряет.

Оба маркера сразу бывают, когда прежнее восстановление доведено по его журналу перед новым: они говорятся в
порядке записи (время изменения файла), иначе отказ нового запуска встал бы перед итогом прежнего.

Маркер убирается в той же транзакции, в которой событие о нём легло в очередь: отказ записи события оставляет
маркер следующему чтению, а не теряет итог; маркер, который не убрался, откатывает событие — иначе каждое
следующее чтение сказало бы его ещё раз.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Final, Mapping, get_args

from awgbot.agent.backups import _files, _wait
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.model import LostDevice, RestoreCode, RestoreMerge, SlotPlan
from awgbot.agent.backups.store import PROVISION
from awgbot.agent.kernel.host import HostRefused, unsettled
from awgbot.agent.kernel.wiring import Start
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Fd, sys_text

log = logging.getLogger("awgbot.agent.backups")

DONE: Final = "restore-done.json"
FAILED: Final = "restore-failed.json"
UI: Final = "restore-ui.json"
ABORTED: Final = "aborted"
_CODES: Final = frozenset(get_args(RestoreCode))
_CASES: Final = frozenset(("same", "rekeyed", "device", "twin", "removed", "restored", "added"))
_LINES: Final = frozenset(("same", "clean", "unreadable", "foreign"))


class _Kept(Exception):
    """Маркер не убрался — событие о нём откатывается вместе с транзакцией."""


def _parsed(raw: bytes) -> dict[str, Any] | None:
    try:
        got = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def _take(ctx: Ctx, path: Path, say: Callable[[dict[str, Any] | None], None]) -> bool:
    """Маркер — прочитать, сказать (`say`, его записи — в транзакции) и убрать одной фиксацией; не JSON-объект
    — `say(None)` и тоже прочь. Ответ — маркер убран и сказан; нет маркера или он не убрался — `False`."""
    try:
        raw = _files.read(path)
    except OSError:
        return False
    try:
        with ctx.store.tx(immediate=True):
            say(_parsed(raw))
            try:
                path.unlink(missing_ok=True)
            except OSError as e:
                raise _Kept(str(e)) from None
    except _Kept as e:
        log.warning("маркер восстановления %s не убран, скажу его при следующем чтении: %s", path.name, e)
        return False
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
    """Такт после старта: итог восстановления просил развернуть обвязку доступа через шлюзы — разворачивает
    операция модуля маршрутов. Итог — отказ операции или окончательный отказ службы хоста: строка журнала (обвязку
    развернёт администратор из чата), просьба снимается. Отказ службы хоста, который не итог (`unsettled`: её нет,
    занята, связь оборвалась посреди развёртывания, она перезапущена и задания не помнит), и отказ базы — сбой
    хода: просьба стоит, ход повторит планировщик. Повтор безопасен: идущему развёртыванию служба хоста второе не
    начнёт, а законченное повтор проверит и доведёт. Пока просьба стоит, доступ говорит «обвязка разворачивается»."""
    if ctx.routing is None or ctx.store.get(PROVISION) != "1":
        return
    try:
        ctx.routing.provision()
    except ApiError as e:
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
    detail = sys_text(str(failed.get("detail") or ""))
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

    def _done(self, path: Path) -> None:
        ctx = self._ctx
        said: list[RestoreMerge | None] = []

        def say(done: dict[str, Any] | None) -> None:     # событие итога и просьба развернуть — с маркером
            if done is None:
                return
            merge = merge_of(done.get("merge"))
            self._report(done, merge)
            if merge is not None and merge.provision:
                with ctx.store.tx(immediate=True):
                    ctx.store.put(PROVISION, "1")
            said.append(merge)

        if not _take(ctx, path, say) or not said:
            return
        merge = said[0]
        if merge is not None:
            try:
                _wait.start(ctx, merge)
            except ApiError as e:
                log.warning("ожидание шлюзов после восстановления не начато: %s", e.data.get("why") or e.name)
        self._ui()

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
            log.warning("следы интерфейса восстановленной копии не переданы: %s", e.data.get("why") or e.name)
            return
        _files.remove(path)


__all__ = ["DONE", "FAILED", "Steps", "UI", "merge_of", "provision", "tell_failed"]
