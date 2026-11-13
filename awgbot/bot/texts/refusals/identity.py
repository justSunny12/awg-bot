"""identity.py — слова отказов предъявления кода: приглашение профиля и код передачи устройства.

Те же, что говорил бот, когда отказ шёл через прежние обёртки активации: кода нет, срок вышел или
цели больше нет — «такого кода нет»; у человека уже свой профиль — «уже есть доступ»;
администратор открыл код передачи — «принимать чужие устройства незачем»; своё же устройство;
устройство другого владельца, когда уже держишь чужие, — правило одного дарителя.

Правило одного дарителя называет, что человек уже держит и от кого: агент в отказе даёт только
номер профиля-дарителя, имена бот читает сам (переданные устройства и стороны первого из них) и
дописывает к данным отказа (`held` — устройства, `donor` — сторона-даритель). Без них назвать
дарителя нечем — тогда «такого кода нет», как прежний отказ без подробностей.

Слова кода администратора — у его обработчика: у того же кода другой отказ значит другое.
Решения базы пишет второй сервер пары — слова отказа действий, пока пользователи на резерве.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

from awgbot.bot.texts.client.activation import ACTIVATION_ALREADY, ACTIVATION_INVALID, OWN_DEVICE_CODE
from awgbot.bot.texts.client.friends import FRIEND_ALREADY_USER, friend_other_donor_refusal
from awgbot.bot.texts.refusals.migration import AWAY

OP: Final = "identity.claim"


def _other_donor(data: Mapping[str, object]) -> str:
    held, donor = data.get("held"), data.get("donor")
    if not isinstance(held, list) or donor is None:
        return ACTIVATION_INVALID
    return friend_other_donor_refusal(held, donor)


def _away(data: Mapping[str, object]) -> str:
    return AWAY.format(name=data.get("peer") or "")


Entry = Union[str, Callable[[Mapping[str, object]], str]]

WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    (OP, "code_unknown"): ACTIVATION_INVALID,
    (OP, "code_expired"): ACTIVATION_INVALID,
    (OP, "target_gone"): ACTIVATION_INVALID,
    (OP, "has_access"): ACTIVATION_ALREADY,
    (OP, "admin"): FRIEND_ALREADY_USER,
    (OP, "own_device"): OWN_DEVICE_CODE,
    (OP, "other_donor"): _other_donor,
    (OP, "reserve_away"): _away,
}
# слова экранов активации уже в разметке сообщения; имя второго сервера — простой текст
MARKUP: Final = frozenset(key for key in WORDS if key[1] != "reserve_away")

__all__ = ["MARKUP", "OP", "WORDS"]
