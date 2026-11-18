"""`fw.drop_put`, `fw.drop_get`, `fw.drop_live` — блокировки адресов: список целиком с
поколением (образ желаемого у службы хоста), что стоит в ядре, расхождение.

Цена ошибки: тот же список, переставленный в ядро, — лишняя транзакция nft на каждом такте
агента; старое поколение, принятое поверх нового, — разблокированное устройство снова
блокируется (или наоборот); отказ nft, после которого принятым считается новый список, —
агент думает, что устройство заблокировано, а пакеты идут; «таблицу не прочитать», отданное
пустым списком, — агент ставит список заново на каждом такте и не видит отказа ядра; правила
iptables 4.2.x, которые постоянный модуль принимает или убирает сам, — окно без блокировок
между снятием прежних правил и постановкой своего списка.
"""
from __future__ import annotations

import ipaddress

import pytest

from awgbot.core.fw.model import DROP_MAX, DropImage
from awgbot.proto.types import Applied

from tests5.core.fw import _make
from tests5.kit.core import outcome

A, B, C = "198.51.100.7", "198.51.100.8", "203.0.113.9"


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


def _drop_chain_holds(nft, key, name):
    """В таблице блокировок есть цепочка пересылки, роняющая пакеты с адресов набора."""
    t = nft.table(key)
    return any(c["hook"] == "forward" and any(f"@{name}" in r and "drop" in r.split() for r in c["rules"])
               for c in t["chains"].values())


def test_the_first_list_is_placed_and_forwarding_from_it_is_dropped(core_system, core_as, nft):
    got = core_as("agent").call("fw.drop_put", addrs=(A, B), gen=1)
    assert got == Applied(True, 1), got
    key, name = nft.find_set(A)
    assert sorted(nft.set_elems(key, name)) == [A, B]
    assert _drop_chain_holds(nft, key, name), f"набор стоит, а пересылку с его адресов ничто не роняет: {nft.table(key)}"
    assert core_as("agent").call("fw.drop_get") == DropImage(1, (A, B))
    assert sorted(core_as("agent").call("fw.drop_live")) == [A, B]


def test_before_any_list_the_image_is_generation_zero_and_empty(core_system, core_as, nft):
    assert core_as("agent").call("fw.drop_get") == DropImage(0, ())
    assert core_as("cli").call("fw.drop_get") == DropImage(0, ()), "терминалу то же, что агенту"


def test_the_same_set_in_another_order_with_repeats_touches_nothing(core_system, core_as, nft):
    agent = core_as("agent")
    agent.call("fw.drop_put", addrs=(A, B), gen=1)
    before = nft.changes()
    got = agent.call("fw.drop_put", addrs=(B, A, B), gen=2)
    assert got.changed is False and got.gen == 2, got
    assert nft.changes() == before, "тот же состав снова ушёл в ядро"
    assert agent.call("fw.drop_get").gen == 2, "поколение того же списка не запомнено"


@pytest.mark.parametrize("gen", [1, 0], ids=["same-gen", "older"])
def test_a_generation_not_newer_with_another_list_is_stale_and_keeps_the_accepted(core_system, core_as, nft, gen):
    agent = core_as("agent")
    agent.call("fw.drop_put", addrs=(A,), gen=1)
    before = nft.changes()
    err = agent.refused("fw.drop_put", addrs=(A, C), gen=gen)
    outcome.assert_refusal(err, "stale", gen=1)
    assert nft.changes() == before
    assert agent.call("fw.drop_get") == DropImage(1, (A,))


def test_an_empty_list_lifts_every_block(core_system, core_as, nft):
    agent = core_as("agent")
    agent.call("fw.drop_put", addrs=(A, B), gen=1)
    assert agent.call("fw.drop_put", addrs=(), gen=2) == Applied(True, 2)
    assert agent.call("fw.drop_live") == ()
    assert agent.call("fw.drop_get") == DropImage(2, ())


@pytest.mark.parametrize("bad", ["198.51.100.7/32", "198.51.100.300", "2001:db8::1", "x", "198.51.100.7 ", ""])
def test_not_an_address_is_invalid_and_never_reaches_the_kernel(core_system, core_as, nft, bad):
    err = core_as("agent").refused("fw.drop_put", addrs=(A, bad), gen=1)
    outcome.assert_refusal(err, "invalid")
    assert nft.changes() == 0 and core_as("agent").call("fw.drop_get") == DropImage(0, ())


def test_the_list_limit_is_the_contract_s(core_system, core_as, nft):
    many = tuple(str(ipaddress.IPv4Address("10.0.0.0") + i) for i in range(DROP_MAX + 1))
    err = core_as("agent").refused("fw.drop_put", addrs=many, gen=1)
    outcome.assert_refusal(err, "invalid", "above_max")
    got = core_as("agent").call("fw.drop_put", addrs=many[:DROP_MAX], gen=1)
    assert got == Applied(True, 1)
    assert len(core_as("agent").call("fw.drop_live")) == DROP_MAX


def test_a_kernel_refusal_is_failed_and_the_accepted_list_stays_the_previous(core_system, core_as, nft):
    agent = core_as("agent")
    agent.call("fw.drop_put", addrs=(A,), gen=1)
    nft.fail("load")
    err = agent.refused("fw.drop_put", addrs=(A, B), gen=2)
    assert err.name == "failed", err
    nft.heal()
    assert agent.call("fw.drop_get") == DropImage(1, (A,)), "непоставленный список стал принятым"
    assert agent.call("fw.drop_put", addrs=(A, B), gen=2) == Applied(True, 2), "повтор после отказа не прошёл"


def test_without_nft_the_put_is_unavailable(core_system, core_as):
    core_system.program("systemctl", out="")
    err = core_as("agent").refused("fw.drop_put", addrs=(A,), gen=1)
    outcome.assert_refusal(err, "unavailable", "program", program="nft")
    assert core_as("agent").call("fw.drop_get") == DropImage(0, ())


def test_live_shows_the_kernel_not_the_image(core_system, core_as, nft):
    """Расхождение видно: руками снятый из ядра адрес в `drop_live` не показывается, а принятое
    остаётся прежним."""
    agent = core_as("agent")
    agent.call("fw.drop_put", addrs=(A, B), gen=1)
    key, name = nft.find_set(A)
    nft.edit_set(key, name, [B])
    assert agent.call("fw.drop_live") == (B,)
    assert agent.call("fw.drop_get") == DropImage(1, (A, B))
    assert core_as("cli").call("fw.drop_live") == (B,)


def test_live_without_the_table_is_empty(core_system, core_as, nft):
    agent = core_as("agent")
    agent.call("fw.drop_put", addrs=(A,), gen=1)
    key, _name = nft.find_set(A)
    nft.drop_table(key)
    assert agent.call("fw.drop_live") == ()


@pytest.mark.parametrize("answer", [dict(out="not json\n"), dict(code=2, err="Error: Operation not permitted\n"),
                                    dict(code=1, err="Error: Could not process rule: Operation not permitted\n")],
                         ids=["garbage", "refused", "refused-code-1"])
def test_live_that_cannot_be_read_is_failed_not_empty(core_system, core_as, answer):
    """«Не прочитать» — не «блокировок нет»: агент иначе ставил бы список заново, не видя отказа."""
    core_system.program("systemctl", out="")
    core_system.program("nft", has=["list"], **answer)
    err = core_as("agent").refused("fw.drop_live")
    assert err.name == "failed", err


def test_live_without_nft_is_unavailable(core_system, core_as):
    err = core_as("agent").refused("fw.drop_live")
    outcome.assert_refusal(err, "unavailable", "program", program="nft")


def test_the_accepted_list_survives_a_restart_and_a_reboot_gets_it_back(core_system, core_env, core_as, nft):
    """Образ — в каталоге состояния службы хоста: после перезапуска принятое то же, а ядро без
    таблицы (перезагрузка) служба хоста приводит к принятому сама."""
    core_as("agent").call("fw.drop_put", addrs=(A, C), gen=5)
    nft.reboot()
    lazy, agent = _make.restarted(core_env)
    try:
        assert agent.call("fw.drop_get") == DropImage(5, (A, C))
        assert sorted(agent.call("fw.drop_live")) == [A, C], "после перезапуска ядро осталось без блокировок"
    finally:
        lazy.close()


def test_blocks_never_run_iptables_even_with_old_rules_on_the_host(core_system, core_as, nft):
    """Правила iptables 4.2.x держат блокировки до своего списка агента и снимаются шагом S8:
    постоянный модуль их не читает, не принимает и не убирает."""
    core_system.program("iptables", out="-P FORWARD ACCEPT\n-A FORWARD -s 198.51.100.66/32 -j DROP\n")
    agent = core_as("agent")
    agent.call("fw.drop_put", addrs=(A,), gen=1)
    agent.call("fw.drop_get")
    agent.call("fw.drop_live")
    agent.call("fw.drop_put", addrs=(A, B), gen=2)
    assert core_system.calls("iptables") == [], [c.argv for c in core_system.calls("iptables")]
    assert agent.call("fw.drop_get") == DropImage(2, (A, B)), "прежнее правило iptables вошло в принятый список"
