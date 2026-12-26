"""_handover.py — передача устройства кодом: выпуск кода, его перевыпуск, достройка принятого кода и
уход держателя вместе с его профилем.

Код — у идентичности: этот модуль решает, что устройство можно передать, и просит выпустить код;
предъявивший становится держателем в транзакции `identity.claim` (достройщик `holder`) — отказ
откатывает её целиком, код остаётся живым. К хосту передача не ходит: пиры те же. Блокировка,
которую поставил сам владелец, снимается с принятым кодом: друг получает работающее устройство. Закрытое
администратором не передаётся ни на одном шаге: ни кодом, ни его перевыпуском, ни принятием.

Правило одного владельца: держать можно устройства только одного владельца — иначе после перевода
«чьё это» у держателя не было бы ответа. Администратору не передают; своё не передают.

Право «устройство твоё» проверяется до вызова, снимком; перевод, вставший между проверкой и выпуском,
гасит коды в своей транзакции, а код, выпущенный после неё, уже никто не гасит — друг прежнего владельца
стал бы держателем устройства нового. Поэтому владелец записи сверяется с действующим ещё раз — в
транзакции выпуска.
"""
from __future__ import annotations

from awgbot.agent.access.model import ADAPTERS, ADMINS, DeviceId, ProfileId, Who
from awgbot.agent.devices._core import Core, failed
from awgbot.agent.devices._say import ref
from awgbot.agent.devices.model import (ADMIN, BLOCKED, GATEWAY, HELD, NO_HANDOVER, NO_KEY, OTHER_DONOR, OWN_DEVICE,
                                        TARGET_GONE, WITHHELD)
from awgbot.agent.identity.model import Claimed, Issued
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Actor

NAME_MAX = 64                                            # как `users.model.Title`


def _admin(who: Who | None) -> bool:
    return who is None or bool(set(who.roles) & ADMINS)


def _open(core: Core, device: DeviceId, *, full: bool) -> None:
    """Закрытое администратором не передаётся; о тихой блокировке знает только администратор (`full`)."""
    by = core.blocking.get().by_admin(device)
    if by is not None:
        raise failed(BLOCKED if full or by == "shown" else WITHHELD)


def handover(core: Core, device: DeviceId) -> Issued:
    who = core.who()
    # администратору и циклу интерфейса право открыто ролью, а не владением: сверять нечего; свой
    # процесс (вызов без актора) — тоже
    owning = who is not None and not set(who.roles) & (ADMINS | ADAPTERS)
    mine = None if who is None else who.profile
    with core.store.tx(immediate=True):
        row = core.must(device)
        if owning and (mine is None or int(row["client_id"]) != int(mine)):
            raise ApiError("stale")                      # устройство перевели после проверки права
        if row["is_gateway"]:
            raise failed(GATEWAY)
        if not row["private_key"]:
            raise failed(NO_KEY)                         # держателю нечего было бы выдать
        if row["holder_client_id"] is not None:
            raise failed(HELD)
        _open(core, device, full=_admin(who))
        # в окне переезда код мог быть выпущен второй записи пары (или перенесён на неё): код у устройства один
        for rec in core.pair(row)[1:]:
            core.identity.code_drop("holder", DeviceId(int(rec["id"])))
        return core.identity.code_issue("holder", device)


def regenerate(core: Core, device: DeviceId) -> Issued:
    """Код заново — только пока прежний жив и устройство ещё у владельца. Условия выдачи (не шлюз,
    есть ключ) проверялись, когда код выпускали: перевыпуск меняет только значение кода."""
    with core.store.tx(immediate=True):
        row = core.must(device)
        if row["holder_client_id"] is not None or not core.identity.code_live("holder", device):
            raise failed(NO_HANDOVER)
        _open(core, device, full=_admin(core.who()))
        return core.identity.code_issue("holder", device)


def _label(core: Core, participant: int) -> str:
    """Подпись основной привязки чата предъявившего: у привязки, которую завело само предъявление, это
    подпись, с которой код предъявлен."""
    try:
        chat = core.identity.get(participant).chat
    except ApiError as e:
        if e.name != "failed":
            raise
        return ""
    return "" if chat is None else str(chat.label)


def claimed(core: Core, claimed: Claimed) -> None:
    target = claimed.target
    if claimed.purpose != "holder" or target is None:
        raise failed(TARGET_GONE)
    participant = int(claimed.participant)
    with core.store.tx(immediate=True):
        row = core.store.get(target)
        # пока код ждал, устройство мог принять другой или его поставили в слот шлюза: передавать нечего
        if row is None or row["holder_client_id"] is not None or row["is_gateway"]:
            raise failed(TARGET_GONE)
        admin = core.identity.admin()
        if admin is not None and int(admin.id) == participant:
            raise failed(ADMIN)
        owned = core.users.of_participant(participant)
        mine = owned.own if owned.own is not None else owned.guest
        owner = int(row["client_id"])
        if mine is not None and mine == owner:
            raise failed(OWN_DEVICE)
        if mine is not None:
            show_new = core.relocation.get().state().show_new
            held = core.store.held(mine, show_new)
            if held and int(held[0]["client_id"]) != owner:
                raise failed(OTHER_DONOR, profile=int(held[0]["client_id"]))
        _open(core, target, full=False)                  # закрыли, пока код ждал: он жив и пригодится, когда откроют
        label = _label(core, participant)
        if mine is None:
            # имя профиля-держателя — раз, при рождении: подпись привязки; нет её — пусто, назовёт показ
            name = label.strip()[:NAME_MAX]
            mine = int(core.users.holder_ensure(participant, name).id)
        else:
            name = owned.name
        for rec in core.pair(row):
            core.store.put(int(rec["id"]), {"holder_client_id": mine})
        core.blocking.get().lift_own(target)
        core.say.handed_over(ref(int(row["id"]), str(row["name"])), core.say.person(owner),
                             ref(participant, label or name))
        actor = core.actor()
        core.access.changed(Actor(actor) if actor is not None else None)


def holders_leaving(core: Core, profile: ProfileId) -> None:
    """Профиль уходит: устройства, которые он держал, возвращаются владельцам (держатель снимается, как
    прежде `ON DELETE SET NULL`); эпизод передачи в историю не пишется, кодов у таких устройств нет.
    Держатель стал владельцем — держать уже нечего: переданное переехало раньше."""
    with core.store.tx():
        if core.store.holder_clear(profile):
            core.access.changed(None)


__all__ = ["claimed", "handover", "holders_leaving", "regenerate"]
