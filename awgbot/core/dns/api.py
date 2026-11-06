"""api.py — договор модуля dns: перехват DNS пользователей."""
from __future__ import annotations

from typing import Protocol

from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    def intercept_present(self) -> bool:
        """Стоит ли в ядре таблица перехвата DNS пользователей и отказа DoT."""

    @act(time="script")
    def intercept_apply(self) -> None:
        """Поставить заново таблицу перехвата DNS пользователей и отказа DoT —
        по текущим настройкам установки (после смены адреса резолвера). Прежние
        правила iptables того же назначения снимаются после того, как таблица
        встала. Обвязка маршрутизации на хосте не закреплена (не разворачивали
        или откатили) — `unavailable{why: not_deployed}`, таблица не ставится;
        генератора обвязки на хосте нет — `unavailable`."""
