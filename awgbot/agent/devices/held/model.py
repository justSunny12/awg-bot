"""model.py — владелец переданного устройства глазами держателя: тип ответа `devices.donor`.

Держатель профиля владельца не читает (ни профиля, ни подписки целиком): его главная показывает только,
закрыт ли доступ на переданных устройствах и почему, и статус подписки владельца. Вид несёт ровно это:
причины блокировки профиля владельца (скрытые тоже — по ним видно, тиха ли приостановка администратора,
как у профиля в ответе `users.get`), статус, конец периода (истёкшую подписку экран узнаёт и до такта
сроков) и вид идущей приостановки. Предел трафика владельца — у модуля трафика (`traffic.owner_limit`),
как назвать владельца — у сторон устройства (`devices.parties`).
"""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.access.model import ProfileId
from awgbot.agent.blocks.model import Reason
from awgbot.agent.subscription.model import PauseMode, Status
from awgbot.agent.users.model import Name
from awgbot.proto.types import Moment


@dataclass(frozen=True)
class Donor:
    profile: ProfileId                                   # владелец устройства
    name: Name                                           # имя профиля владельца
    blocked: list[Reason]                                # причины блокировки профиля владельца, все
    status: Status
    end: Moment | None                                   # конец периода; `None` — без срока или открытая приостановка
    pause: PauseMode | None                              # вид идущей приостановки; `None` — её нет


__all__ = ["Donor"]
