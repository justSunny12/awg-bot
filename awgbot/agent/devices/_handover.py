"""_handover.py — передача устройства кодом: выпуск кода, его перевыпуск и достройщик `holder`.

Код — у идентичности: этот модуль решает, что устройство можно передать, и
просит выпустить код; предъявивший становится держателем в транзакции
`identity.claim` — отказ достройщика откатывает её целиком, код остаётся живым;
наборы доступа через шлюзы сводятся уже после коммита (`after`).

Правило одного владельца: держать можно устройства только одного владельца —
иначе после перевода «чьё это» у держателя не было бы ответа.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Final

from awgbot.agent.access.model import DeviceId
from awgbot.agent.devices.model import ADMIN, GATEWAY, HELD, NO_HANDOVER, NO_KEY, OTHER_DONOR, OWN_DEVICE
from awgbot.agent.identity.model import TARGET_GONE, Claimed, Issued, ParticipantId
from awgbot.proto.errors import ApiError

if TYPE_CHECKING:
    from awgbot.agent.devices.ops import Devices

# имя профиля-держателя, если предъявивший не назвался: его видят в списках администратора
HOLDER_NAME: Final = "Друг"
NAME_MAX: Final = 64


def _failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def handover(d: Devices, device: DeviceId) -> Issued:
    row = d._must(device)
    if d._gateway(row):
        raise _failed(GATEWAY)
    if not row["private_key"]:
        raise _failed(NO_KEY)                            # держателю нечего было бы выдать
    if row["holder_client_id"] is not None:
        raise _failed(HELD)
    return d._identity.code_issue("holder", device)


def regenerate(d: Devices, device: DeviceId) -> Issued:
    """Код передачи заново — только пока прежний жив и устройство ещё у владельца. Условия
    выдачи (не шлюз, есть ключ) проверялись, когда код выпускали: перевыпуск меняет только
    значение уже выданного кода и их не повторяет."""
    row = d._must(device)
    if row["holder_client_id"] is not None or not d._identity.code_live("holder", device):
        raise _failed(NO_HANDOVER)
    return d._identity.code_issue("holder", device)


def _label(d: Devices, participant: ParticipantId) -> str:
    """Имя у поставщика — подпись основной привязки Telegram: у привязки, которую завело само
    предъявление, это подпись, с которой вызывающий предъявил код."""
    try:
        bindings = d._identity.get(participant).bindings
    except ApiError:
        return ""
    return next((b.label for b in bindings if b.provider == "telegram"), "")


def after(d: Devices, claimed: Claimed) -> Callable[[], None] | None:
    """Что свести после коммита предъявления кода передачи: устройство с доступом через шлюзы —
    его адрес теперь в наборе держателя, наборы сверяет порт маршрутизации; без доступа —
    нечего (условие — флаг самого устройства, как было у прежнего слоя)."""
    row = d._store.get(claimed.target) if claimed.target is not None else None
    return d.resync if row is not None and row["routing_on"] else None


def claimed(d: Devices, claimed: Claimed) -> None:
    target = claimed.target
    if claimed.purpose != "holder" or target is None:
        raise _failed(TARGET_GONE)
    participant = claimed.participant
    with d._store.tx(immediate=True):
        row = d._store.get(target)
        if row is None:
            raise _failed(TARGET_GONE)
        admin = d._identity.admin()
        if admin is not None and admin.id == participant:
            raise _failed(ADMIN)
        owned = d._users.of_participant(participant)
        mine = owned.own if owned.own is not None else owned.holder
        owner = int(row["client_id"])
        if mine is not None and mine == owner:
            raise _failed(OWN_DEVICE)
        held = d._store.held(mine, d._p.migration.visible()) if mine is not None else []
        if held and int(held[0]["client_id"]) != owner:
            raise _failed(OTHER_DONOR, profile=int(held[0]["client_id"]))
        if mine is None:
            # имя профиля — раз, при рождении; дальше человека зовут по имени аккаунта
            name = (_label(d, participant) or HOLDER_NAME).strip()[:NAME_MAX]
            mine = d._users.holder_ensure(participant, name).id
        for peer in d._pair(row):
            d._store.put(int(peer["id"]), {"holder_client_id": mine})
