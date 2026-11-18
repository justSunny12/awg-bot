"""guard.py — проверки прав для диспетчера и цель операции для журнала действий (`api.Guard`).

Порядок причин отказа — так, чтобы по причине нельзя было узнать больше, чем «нельзя»:
- `no_rule` — первой: операция без записи закрыта всем, и кто бы ни спрашивал, слышит одно;
- `role` — раньше `via`: кто роли не имеет, не должен узнавать, что операция открыта кому-то
  через другого поставщика (что администратор с терминала её зовёт); `via` слышит только тот, у
  кого роль есть, — ему это и нужно знать, чтобы пойти правильным путём;
- `fenced` — после `via` и до разбора аргументов: о сервере без кворума слышит тот, кому действие
  иначе было бы можно, а годятся ли аргументы и чья цель, под ограждением не узнать;
- `owner` — последним и после разбора аргументов (это решает диспетчер): чужая, несуществующая и
  неназванная цель — одно слово.

Ограждение. Сервер, лишённый кворума, решений в базу не пишет, а тело действия успело бы
совершить своё на хосте — поэтому действию отказывают здесь, до тела, кто бы ни звал: чат или
терминал. Исполняются только действия, которым это разрешило правило (`Rule.fenced`); чтения не
закрываются. Лишён ли сервер кворума, модуль не знает сам — спрашивает порт `Fence`; у роли без
пары серверов его исполнение «ограждения нет» отвечает «не ограждён».
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final, Mapping, TypeGuard

from awgbot.agent.access._core import Core, denied, via_of
from awgbot.agent.access.model import ADAPTERS, FENCE_UNREAD, FENCED, NO_RULE, OWNER, ROLE, STAFF, VIA
from awgbot.proto.errors import ApiError

if TYPE_CHECKING:
    from awgbot.proto.dispatch import Op, Session       # диспетчер тянет транспорт — модулю нужны только имена типов

log = logging.getLogger("awgbot.agent")

ROOT: Final = "cli:root"
# роли, которые цель не доказывают, если операцию им открыла сама эта роль
_FREE: Final = STAFF | ADAPTERS


def _whole(value: object) -> TypeGuard[int]:
    """Номер ресурса: целое, не булево, не меньше единицы."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


class Guard:
    def __init__(self, core: Core) -> None:
        self._core: Final = core

    def authorize(self, session: "Session", actor: str | None, op: "Op") -> None:
        rule = self._core.rules.get(op.name)
        if rule is None:
            raise denied(NO_RULE)
        if actor is None:
            raise denied(ROLE)
        if not rule.anyone:
            if not rule.roles:
                raise denied(ROLE)                       # для своих: с провода — никому, роли не смотрим
            with self._core.snapshot():
                roles = self._core.look(actor).roles
                # Установка без администратора: назначить его вправе root этого хоста — у его
                # привязки участника ещё нет, а значит и роли; кроме терминала так не входит никто.
                first = rule.unclaimed and actor == ROOT and self._core.actors.get().unclaimed()
            if not roles & rule.roles and not first:
                raise denied(ROLE)
        if rule.via and via_of(actor) not in rule.via:
            raise denied(VIA)
        if not rule.fenced and op.kind == "act":
            self._unfenced(op.name)

    def _unfenced(self, op: str) -> None:
        """Действие вне разрешённых под ограждением идёт дальше, только если сервер кворума не
        лишён. Порт не ответил — действие тоже не исполняется: «не узнал» — не «не ограждён», а
        тело успело бы сделать на хосте то, что база под ограждением не запишет."""
        fence = self._core.fence.get()                   # непоставленный порт — ошибка сборки, а не «не узнал»
        try:
            on = fence.fenced()
        except Exception:                                # noqa: BLE001 — порт соседа: любой его сбой — «не узнал»
            log.exception("%s: ограждён ли сервер, прочитать не удалось — действие не исполнено", op)
            raise ApiError("unavailable", {"why": FENCE_UNREAD}) from None
        if on:
            raise denied(FENCED)

    def authorize_args(self, session: "Session", actor: str | None, op: "Op", kwargs: Mapping[str, object]) -> None:
        rule = self._core.rules.get(op.name)
        if rule is None:
            raise denied(NO_RULE)
        if rule.owning == "none":
            return
        # Цель без номера — отказ любому, администратору тоже: правило назвало аргумент, которого
        # операция не дала, и пропустить её — значит действовать вслепую.
        target = kwargs.get(rule.arg) if rule.arg else None
        if actor is None or not _whole(target):
            raise denied(OWNER)
        with self._core.snapshot():
            seen = self._core.look(actor)
            # Цель не доказывает только тот, кому операцию открыла роль, которая от этого
            # освобождает: администратор второго сервера, прошедший операцию пользователем
            # этого, доказывает цель как пользователь.
            if seen.roles & _FREE & rule.roles:
                return
            if rule.owning == "profile":
                mine = seen.profile is not None and target == seen.profile
            elif rule.owning == "self":
                mine = target in (seen.profile, seen.holder)     # `None` не цель: номер уже проверен
            elif rule.owning == "donor":
                mine = target in (seen.profile, seen.holder) or any(h.owner == target for h in seen.held)
            elif rule.owning == "device":
                owner, holder = self._core.owners.get().device_owners(target)
                mine = ((seen.profile is not None and owner == seen.profile)
                        or (seen.holder is not None and holder == seen.holder))
            elif rule.owning == "owned":
                owner, _holder = self._core.owners.get().device_owners(target)
                mine = seen.profile is not None and owner == seen.profile
            else:
                mine = False                             # правило, которого исполнитель не знает, не пропускает
        if not mine:
            raise denied(OWNER)

    def target_of(self, op: str, kwargs: Mapping[str, object]) -> str:
        rule = self._core.rules.get(op)
        if rule is None or not rule.target or not rule.arg:
            return ""
        value = kwargs.get(rule.arg)
        return f"{rule.target}:{value}" if _whole(value) else ""


__all__ = ["Guard"]
