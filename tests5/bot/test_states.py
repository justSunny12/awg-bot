"""Группы и состояния диалогов — те же имена, что у выпущенного бота, без групп резерва.

Имя состояния («Группа:поле») — ключ шага диалога в памяти диалогов: другое имя у того же
шага — диалог, начатый до обновления кода, не узнаётся.
"""
from __future__ import annotations

import inspect

from aiogram.fsm.state import State, StatesGroup

from awgbot.bot import states

# группа → поля по порядку — как у выпущенного бота, без четырёх групп резерва и без групп ввода у шлюза: они одной
# группой (`GatewayInput`); код с экрана шлюза принимается без шага диалога (`GatewayJoinCode`)
RELEASED: dict[str, tuple[str, ...]] = {
    "AddDevice": ("name", "traffic"),
    "AddDeviceGuide": ("name", "traffic"),
    "CreateClient": ("name", "limit", "traffic"),
    "EditName": ("value",),
    "PauseDays": ("value",),
    "EditPeriod": ("start", "end"),
    "EditDeviceName": ("value",),
    "EditLimit": ("value",),
    "EditTrafficLimit": ("value",),
    "AdminAddDevice": ("name", "traffic"),
    "AdminSelfAddDevice": ("name", "traffic"),
    "SettingsInput": ("value",),
    "MigrationPort": ("value",),
    "RoutingDomains": ("value",),
    "Broadcast": ("targets", "days", "text"),
    "EmailSetup": ("address", "imap_host", "imap_port", "smtp_host", "smtp_port", "password"),
    "BackupPassphrase": ("first", "second"),
}
# группы, которых у выпущенного бота не было; в перечне состояний — перед названной группой
ADDED: dict[str, tuple[str, tuple[str, ...]]] = {"MigrationSubnet": ("RoutingDomains", ("value",)),
                                                   "GatewayInput": ("MigrationPort", ("value",))}
RESERVE = ("ReserveInviteCode", "ReserveDnsToken", "PeerCode", "ReserveAcceptToken")


def _groups() -> dict[str, type[StatesGroup]]:
    return {name: g for name, g in vars(states).items()
            if inspect.isclass(g) and issubclass(g, StatesGroup) and g is not StatesGroup}


def test_the_groups_are_those_of_the_release_in_order():
    assert [name for name in _groups() if name not in ADDED] == list(RELEASED)
    names = list(_groups())
    assert all(names[names.index(name) + 1] == before for name, (before, _) in ADDED.items())
    assert not set(RESERVE) & set(vars(states))


def test_every_state_keeps_its_released_name():
    for name, group in _groups().items():
        fields = tuple(k for k, v in vars(group).items() if isinstance(v, State))
        assert fields == (ADDED[name][1] if name in ADDED else RELEASED[name]), name
        assert group.__state_names__ == tuple(f"{name}:{f}" for f in fields), name
        assert all(getattr(group, f).state == f"{name}:{f}" for f in fields)


def test_state_names_are_unique_across_groups():
    names = [s for g in _groups().values() for s in g.__state_names__]
    assert len(names) == len(set(names))
