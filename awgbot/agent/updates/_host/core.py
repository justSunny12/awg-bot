"""core.py — сторона хоста модуля updates над клиентом службы хоста и каталогом меток.

Архив — содержимым безымянного файла (дескриптор с начала): провод отдаёт службе хоста свою копию дескриптора,
файл исчезает с закрытием — при любом исходе от архива ничего не остаётся. Файл подписи длиннее предела подписью
быть не может, а в вызов не помещается: уходит заведомо негодный текст — служба хоста откажет «не по форме».
"""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Final

from awgbot.agent.kernel.host import HostClient
from awgbot.agent.updates._host.marks import Marks
from awgbot.core.unit import api as unit_api
from awgbot.core.update import api as update_api
from awgbot.core.update.model import SIG_MAX, Accepted, PrevData, UpdateState
from awgbot.proto.types import Fd

log = logging.getLogger("awgbot.agent.updates")

AGENT_UNIT: Final = "awg-agent.service"
_SIG_OVERSIZE: Final = "?"


class Core:
    """`data_dir` — каталог данных агента (метки установщика); не назван — меток нет."""

    def __init__(self, host: HostClient, data_dir: str | Path | None = None) -> None:
        self._update: Final = host.of("update", update_api.Api)
        self._unit: Final = host.of("unit", unit_api.Api)
        self._marks: Final = Marks(Path(data_dir) if data_dir is not None else None)

    # ── служба хоста ─────────────────────────────────────────────────────────
    def apply(self, archive: bytes, sig: str, hold: str, sha256: str) -> Accepted:
        text = sig if len(sig) <= SIG_MAX else _SIG_OVERSIZE
        with tempfile.TemporaryFile(prefix="awg-bot-update-") as f:
            f.write(archive)
            f.flush()
            f.seek(0)
            got = self._update.apply(Fd(f.fileno()), text, hold, sha256)
        if not got.signed:
            log.warning("обновление: v%s принят службой хоста без подписи — в установленной поставке нет ключей",
                        got.version)
        return got

    def state(self) -> UpdateState:
        return self._update.state()

    def alive(self) -> None:
        self._update.alive()

    def commit(self) -> None:
        self._update.commit()

    def revert(self, to: str = "") -> None:
        self._update.revert(to)

    def revert_ready(self, to: str = "") -> bool:
        return bool(self._update.revert_ready(to))

    def prev_sweep(self, far: bool = False) -> PrevData:
        return self._update.prev_sweep(far)

    def restart(self) -> None:
        self._unit.restart(AGENT_UNIT)

    # ── метки ────────────────────────────────────────────────────────────────
    def digest_take(self) -> str | None:
        return self._marks.digest_take()

    def guard_armed(self) -> bool:
        return self._marks.guard_armed()

    def ok_put(self, text: str) -> bool:
        return self._marks.ok_put(text)

    def rolled(self) -> dict[str, Any]:
        return self._marks.rolled()

    def rolled_put(self, mark: dict[str, Any]) -> bool:
        return self._marks.rolled_put(mark)

    def rolled_drop(self, at: str) -> None:
        self._marks.rolled_drop(at)

    def first_failed_take(self) -> str | None:
        return self._marks.first_failed_take()

    def aborted_take(self) -> dict[str, Any] | None:
        return self._marks.aborted_take()


__all__ = ["AGENT_UNIT", "Core"]
