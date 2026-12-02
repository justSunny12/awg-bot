"""_host — сторона хоста модуля updates: установка выпуска через службу хоста и метки установщика.

Служба хоста (`update.*`, `unit.restart`): установщик останавливает и заменяет саму службу, поэтому идёт
временным юнитом вне её группы процессов; агент приносит архив дескриптором и подпись текстом, а принимать ли
архив, решает служба хоста — по ключам подписи установленной поставки. Занятость установщика и идущие задания — её
чтение `update.state` (агент чужих процессов не пробует). Отказ — `kernel.host.HostRefused` как есть.

Метки — файлы каталога данных агента, договор «установщик ↔ агент» (имена и формы — прежние: их читает и код
прежней версии после отката): `installed-digest` («<версия> <sha256>» архива, совпавшего с выпуском), `update-guard`
(сторож обновления взведён), `update-ok` (отметка жизни «<версия> <момент>» — пишет агент), `update-rolled-back`
(JSON `{version, prev, at, minutes}`; агент дописывает `taken` и `tag`), `update-first-failed`
(установщик отказал до остановки службы; первое слово — версия, на которую шёл), `update-aborted` (JSON
`{variant, at}` — обрыв установки). Каталог не назван — меток нет: сторож не взведён, ничего не лежит.
"""
from __future__ import annotations

from typing import Any, Protocol

from awgbot.core.update.model import Accepted, PrevData, UpdateState


class Host(Protocol):
    # ── служба хоста ─────────────────────────────────────────────────────────
    def apply(self, archive: bytes, sig: str, hold: str, sha256: str) -> Accepted:
        """Отдать поставку (`update.apply`): архив — дескриптором безымянного файла, подпись — текстом."""
        ...

    def state(self) -> UpdateState:
        """Два факта службы хоста (`update.state`): `busy` — идёт установка, фиксация, откат или
        восстановление; `jobs` — виды идущих заданий. Не узнать — отказ."""
        ...

    def alive(self) -> None:
        """Фиксация по отметке жизни (`update.alive`)."""
        ...

    def commit(self) -> None:
        ...

    def revert(self) -> None:
        ...

    def revert_ready(self) -> bool:
        """Есть ли на что откатиться (`update.revert_ready`); не узнать — отказ."""
        ...

    def prev_sweep(self) -> PrevData:
        ...

    def restart(self) -> None:
        """Перезапустить службу агента (`unit.restart("awg-agent.service")`): ответ — до остановки."""
        ...

    # ── метки установщика ────────────────────────────────────────────────────
    def digest_take(self) -> str | None:
        """`installed-digest` — прочитать и убрать; нет — `None`."""
        ...

    def guard_armed(self) -> bool:
        ...

    def ok_put(self, text: str) -> bool:
        """Отметка жизни `update-ok`; `False` — не записалась."""
        ...

    def rolled(self) -> dict[str, Any]:
        """Метка отката сторожем, не убирая; нет или не читается — пусто."""
        ...

    def rolled_put(self, mark: dict[str, Any]) -> bool:
        """Переписать метку отката; `False` — не записалась."""
        ...

    def rolled_drop(self, at: str) -> None:
        """Убрать метку отката — только ту же (`at`): метку следующего отката не трогать."""
        ...

    def first_failed_take(self) -> str | None:
        """`update-first-failed` — версия (пусто — не узнана) и метка прочь; нет — `None`."""
        ...

    def aborted_take(self) -> dict[str, Any] | None:
        """`update-aborted` — прочитать и убрать; нет — `None`, не читается — пусто."""
        ...


__all__ = ["Host"]
