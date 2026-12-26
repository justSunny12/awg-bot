"""Мир резервных копий стенда экранов: копия, снятая самим сервером, — байтами, которые пришлёт человек, и итог
восстановления маркером на диске, как его кладёт сценарий восстановления вне агента.

Копию снимает администратор операцией, как кнопкой «💾 Сделать сейчас»: она настоящая — шифрована ключевой фразой
сервера, с меткой и базой, и осмотр агента судит её своим кодом. Службе хоста нужна выгрузка набора `backup`
(`host_copy.CopyHost`). Итог восстановления — маркер `restore-done.json` с полями `RestoreReport` и шаг старта
`backups.restore_done`, который роль прошла бы после перезапуска: процесса стенд не перезапускает.
"""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from typing import Any

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import Made

from .world import World

DONE = "restore-done.json"                       # `backups/starts.py`: маркер удачного восстановления
DONE_STEP = "backups.restore_done"
FAILED = "restore-failed.json"                   # маркер отказа восстановления


@dataclass
class Sent:
    """Байты файла, который пришлёт человек: мир кладёт их до шагов, шаг «файл» берёт вызовом."""
    data: bytes = b""

    def __call__(self) -> bytes:
        assert self.data, "мир не положил байты файла"
        return self.data


async def copy(w: World, into: Sent) -> None:
    """Копия сейчас — от администратора; её байты — в `into`."""
    made: Made = await w.wire(w.admin, backups_api.Api, "backups", "make")
    assert len(made.names) == 1, f"копия — не один файл: {made.names}"
    fd = await asyncio.to_thread(w.inner("backups").open, made.names[0])
    with os.fdopen(fd, "rb") as f:
        into.data = f.read()


def _start(w: World, name: str) -> None:
    for module in w.agent.rig.assembled.modules:
        for step in module.starts:
            if step.name == name:
                step.run()
                return
    raise AssertionError(f"шага старта {name} у роли нет")


def _marker(w: World, name: str, body: dict[str, Any]) -> None:
    data = w.agent.rig.site.data_dir
    assert data is not None, "у роли стенда нет каталога данных"
    (data / name).write_text(json.dumps(body), encoding="utf-8")


async def restored(w: World, created_at: str, lost: list[dict[str, Any]], line: str = "same",
                   slots: list[dict[str, Any]] | None = None) -> None:
    """Восстановление прошло: маркер итога слияния (`lost` — не вставшие устройства: `device`, `profile`, `address`,
    `profile_id`; `slots` — шлюзы плана: `slot`, `case`, `name`, `label`, `link_if`) и шаг старта, который его
    читает и говорит отчёт."""
    merge = {"line": line, "empty": False, "created_at": created_at, "slots": slots or [], "lost": lost}
    _marker(w, DONE, {"created_at": created_at, "merge": merge})
    await asyncio.to_thread(_start, w, DONE_STEP)


async def failed(w: World, code: str, detail: str = "") -> None:
    """Восстановление не прошло: маркер отказа, как его кладёт сценарий восстановления (`code` — `RestoreCode`), и
    тот же шаг старта."""
    _marker(w, FAILED, {"code": code, "detail": detail})
    await asyncio.to_thread(_start, w, DONE_STEP)


__all__ = ["DONE", "DONE_STEP", "FAILED", "Sent", "copy", "failed", "restored"]
