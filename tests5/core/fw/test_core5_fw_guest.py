"""Блокировки и учёт в сборке службы хоста для гостевой зоны (`core/guest.py`): `drop_*`,
`acct_*` над таблицами зоны, образы — в памяти процесса гостя (каталога состояния нет) либо
в каталоге зоны; прочие операции `fw` там отвечают `denied{why: class}`.

Цена ошибки: образ блокировок гостя, записанный в каталог состояния службы хоста сервера, —
чужие данные на хосте вне зоны; образ «в памяти», который не держится между вызовами, —
у гостя заблокированные устройства снова ходят после первого же такта; каталог, который
сборка не читает при следующем старте, — блокировки гостя теряются при его перезапуске.
"""
from __future__ import annotations

import pytest

from awgbot.core.fw.model import AcctDevice, DropImage
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Applied

from tests5.core.fw._make import HOST_STATE_DIR
from tests5.core.fw._nft import Nft
from tests5.kit.core import assembly, contract, outcome

A, B = "198.51.100.7", "198.51.100.8"


@pytest.fixture()
def nft(core_system):
    return Nft(core_system)


def test_blocks_in_memory_hold_between_calls_and_write_nothing_to_disk(core_system, core_guest, nft):
    before = core_system.tree("/")
    assert core_guest.fw.drop_put(addrs=(A, B), gen=1) == Applied(True, 1)
    assert core_guest.fw.drop_get() == DropImage(1, (A, B)), "образ в памяти гостя не держится"
    assert sorted(core_guest.fw.drop_live()) == [A, B]
    assert core_guest.fw.drop_put(addrs=(B, A), gen=2).changed is False
    assert core_system.tree("/") == before, "сборка без каталога состояния писала на диск"
    assert all(c.cwd == "zone" for c in core_system.calls("nft")), "nft гостя запущен мимо исполнителя зоны"


def test_blocks_in_a_directory_survive_the_next_build(core_system, core_zone, nft):
    folder = core_system.dir("/var/lib/awg-bot-guest/state", 0o700)
    first = assembly.guest_host(core_system, core_zone, state=folder)
    first.fw.drop_put(addrs=(A,), gen=3)
    assert core_system.tree(core_system.logical(folder)), "образ не лёг в каталог зоны"
    again = assembly.guest_host(core_system, core_zone, state=folder)
    assert again.fw.drop_get() == DropImage(3, (A,)), "образ из каталога не прочитан новой сборкой"
    assert not core_system.tree(HOST_STATE_DIR), "образ гостя лёг в каталог состояния службы хоста сервера"


def test_memory_images_do_not_outlive_the_build(core_system, core_zone, nft):
    first = assembly.guest_host(core_system, core_zone, state=None)
    first.fw.drop_put(addrs=(A,), gen=1)
    again = assembly.guest_host(core_system, core_zone, state=None)
    assert again.fw.drop_get() == DropImage(0, ())


def test_stale_and_invalid_answer_as_on_the_host(core_system, core_guest, nft):
    core_guest.fw.drop_put(addrs=(A,), gen=2)
    with pytest.raises(ApiError) as e:
        core_guest.fw.drop_put(addrs=(B,), gen=1)
    outcome.assert_refusal(e.value, "stale", gen=2)
    with pytest.raises(ApiError) as e:
        core_guest.fw.drop_put(addrs=("x",), gen=3)
    assert e.value.name == "invalid", e.value


def test_accounting_runs_over_the_zone_tables(core_system, core_guest, nft):
    assert core_guest.fw.acct_get() is None
    assert core_guest.fw.acct_put(links=("awglink1",), subnets=("10.8.1.0/24",), pair_peer4=None,
                                  devices=(AcctDevice(1, "10.8.1.2"),)) is True
    got = core_guest.fw.acct_get()
    assert got is not None and got.up == {"10.8.1.2": "d1_up"}, got


@pytest.mark.parametrize("name", ["host_put", "host_state", "host_accepted", "gw_table", "gw_local", "gw_set_put"])
def test_the_host_and_gateway_tables_are_not_the_guest_s(core_system, core_guest, nft, name):
    fn = getattr(core_guest.fw, name)
    with pytest.raises(ApiError) as e:
        fn(**contract.sample_args(f"fw.{name}"))
    outcome.assert_refusal(e.value, "denied", "class")
    assert core_system.calls("nft") == []
