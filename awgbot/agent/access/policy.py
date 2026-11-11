"""policy.py — политика прав: одна запись на операцию агента.

Операции без записи закрыты всем внешним акторам (`denied{why: no_rule}`):
новая операция не становится доступной, пока её права не названы здесь.
Из той же записи берётся цель для журнала действий — права на цель и запись
о ней не могут разойтись.

Запись с пустыми `roles` и без `anyone` — операция для своих: её зовут модули
агента в своём процессе, мимо диспетчера; с провода она не доступна никому.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Mapping

from awgbot.agent.access.model import Owning, RoleName, Via


@dataclass(frozen=True)
class Rule:
    """Права на одну операцию. `roles` — кому можно (пусто — никому снаружи:
    операцию зовут только модули агента в своём процессе); `anyone` — можно и
    актору без ролей и без участника (предъявить код). `admin` и `peer_admin`
    проходят правило владения всегда: цель им не нужно доказывать. `owning` и
    `arg` — правило владения и имя аргумента с целью; `via` — через каких
    поставщиков операция доступна (пусто — через любого). `target` — вид цели
    для журнала действий (`profile`, `device`; пусто — цели нет). `unclaimed` —
    операция открыта терминалу сервера (`cli:root`), пока роли `admin` нет ни
    у кого: на установке без администратора root и есть тот, кто вправе его
    назначить, а участника у его привязки ещё нет."""
    roles: frozenset[RoleName] = frozenset()
    anyone: bool = False
    unclaimed: bool = False
    owning: Owning = "none"
    arg: str = ""
    via: frozenset[Via] = frozenset()
    target: str = ""


ADMINS: Final[frozenset[RoleName]] = frozenset({"admin"})
STAFF: Final[frozenset[RoleName]] = frozenset({"admin", "peer_admin"})

_OWN: Final = Rule()                                     # только модули агента в своём процессе
_TERMINAL: Final = Rule(roles=ADMINS, via=frozenset({"cli"}))   # администратор с терминала сервера

POLICY: Final[Mapping[str, Rule]] = {
    "access.whoami": Rule(anyone=True),
    # identity: кто это — знать нужно только самому агенту (клиенту хватает whoami)
    "identity.of_binding": _OWN,
    "identity.get": _OWN,
    "identity.admin": _OWN,
    "identity.peer_admin": _OWN,
    # код предъявляет кто угодно — в том числе посторонний: кодом он и перестаёт им быть
    "identity.claim": Rule(anyone=True, via=frozenset({"telegram"})),
    "identity.code_issue": _OWN,
    "identity.code_drop": _OWN,
    "identity.code_retarget": _OWN,
    "identity.code_live": _OWN,
    "identity.admin_code": Rule(roles=ADMINS, via=frozenset({"cli"}), unclaimed=True),
    "identity.admin_put": _OWN,
    "identity.peer_admin_put": _OWN,
    "identity.label_put": _OWN,
    "identity.participant_drop": _OWN,
    "identity.apikey_issue": _TERMINAL,
    "identity.apikey_revoke": _TERMINAL,
    "identity.apikey_list": _TERMINAL,
    "identity.apikey_verify": _OWN,                      # ключ сверяет привет сессии, не клиент
}
