"""routing.py — часть пакета notices (см. __init__): замечание о шлюзе
РФ-доступа при запуске и включении, уведомления владельцу и держателям
переданных устройств о выдаче и отзыве РФ-доступа.

Тексты — у слов доступа через шлюзы (`render/routing.py`); здесь прежние имена:
те же строки и функции, которые сами берут ссылку на человека и слова зондов.
"""

from __future__ import annotations

from awgbot.render.routing import GW_DOWN_EFFECT as ROUTING_GW_DOWN_EFFECT  # noqa: F401  — прежнее имя
from awgbot.render.routing import GRANTED_NOTICE as ROUTING_GRANTED_NOTICE  # noqa: F401  — прежнее имя
from awgbot.render.routing import REVOKED_NOTICE as ROUTING_REVOKED_NOTICE  # noqa: F401  — прежнее имя
from awgbot.render.routing import gateway_warning, granted_holder, revoked_holder
from awgbot.render.slots import gateways_full  # noqa: F401  — отказ общий с модулем слотов агента
from awgbot.util.textfmt import client_link


def routing_gateway_warning(verdict: str, *, at_start: bool, gw: str = "") -> str:
    """Замер шлюза не прошёл: см. `render.routing.gateway_warning`; PROBE_OK — пусто."""
    from awgbot.infra import routing as _rt
    return gateway_warning(verdict, at_start=at_start, gw=gw, ok=_rt.PROBE_OK, no_path=_rt.PROBE_NO_PATH)


def routing_granted_holder_notice(donor) -> str:
    return granted_holder(client_link(donor))


def routing_revoked_holder_notice(donor) -> str:
    return revoked_holder(client_link(donor))
