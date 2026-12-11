"""events.py — что выпускает модуль routing: выдача и отзыв доступа, переключение слота, недоступность и
возврат, запасные слоты, отказ применения и отбой (раз на эпизод — `routing.apply_told`, ключ
`rt_infra_announced`), источники общих списков, исход развёртывания обвязки и выключенная им системная служба
dnsmasq. Действий «после доставки» нет."""
from __future__ import annotations

from typing import Final

from awgbot.proto.events import (evt_regionalRouting_access_granted, evt_regionalRouting_access_revoked,
                                 evt_regionalRouting_apply_failed, evt_regionalRouting_apply_restored,
                                 evt_regionalRouting_gateway_switched, evt_regionalRouting_lists_source_restored,
                                 evt_regionalRouting_lists_update_failed, evt_regionalRouting_provision,
                                 evt_regionalRouting_restored, evt_regionalRouting_standby_down, evt_regionalRouting_standby_up,
                                 evt_regionalRouting_system_dnsmasq_disabled, evt_regionalRouting_unavailable)

EMITS: Final = (evt_regionalRouting_access_granted, evt_regionalRouting_access_revoked,
                evt_regionalRouting_apply_failed, evt_regionalRouting_apply_restored,
                evt_regionalRouting_gateway_switched, evt_regionalRouting_lists_source_restored,
                evt_regionalRouting_lists_update_failed, evt_regionalRouting_provision,
                evt_regionalRouting_system_dnsmasq_disabled, evt_regionalRouting_restored, evt_regionalRouting_standby_down,
                evt_regionalRouting_standby_up, evt_regionalRouting_unavailable)
ACKS: Final[frozenset[str]] = frozenset()
ONCE: Final = frozenset({"routing.apply_told"})

__all__ = ["ACKS", "EMITS", "ONCE"]
