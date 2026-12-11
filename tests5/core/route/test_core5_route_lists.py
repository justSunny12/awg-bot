"""`route.domains_put` — списки доменов резолвера пользователей: какие домены наполняют какие
наборы назначений. Конфиг собирает служба хоста, проверяет резолвером и перезапускает его
один раз на все списки; не принят — прежний конфиг возвращён.

Цена ошибки: рестарт резолвера на каждый список — пользователи без DNS по секунде на список
при каждой правке; непринятый конфиг, оставшийся на месте, — резолвер не поднимается после
следующей перезагрузки, у всех пользователей нет DNS; тот же набор списков, переписанный и
перезапущенный, — разрыв DNS на каждом такте агента; домен не по форме в конфиге — строка
dnsmasq от root из присланного.
"""
from __future__ import annotations

import pytest

from awgbot.core.route.model import DomainList

from tests5.core.route import _make

LISTS = (DomainList("vpn_base", ("gosuslugi.ru", "ozon.ru")), DomainList("vpn_u2", ("ozon.ru", "lk.bank.ru")))


@pytest.fixture()
def k(core_system):
    nft, _ip = _make.host(core_system)
    return nft


def _restarts(system):
    return [c for c in system.calls("systemctl") if "restart" in c.args and _make.RESOLVER_UNIT in c.args]


def _prepare(core_as):
    agent = core_as("agent")
    for name in ("vpn_base", "vpn_u2"):
        agent.call("route.dst_ensure", name=name)
    return agent


def test_the_lists_land_in_one_config_checked_and_applied_by_one_restart(core_system, core_as, k):
    agent = _prepare(core_as)
    before = core_system.tree("/etc")
    assert agent.call("route.domains_put", lists=LISTS) is True
    changed = _make.changed_files(before, core_system.tree("/etc"))
    texts = [d.decode() for d in changed.values() if d is not None]
    assert texts, "конфиг резолвера со списками не записан"
    text = "\n".join(texts)
    for domain in ("gosuslugi.ru", "ozon.ru", "lk.bank.ru"):
        assert domain in text, domain
    assert "vpn_base" in text and "vpn_u2" in text
    assert any("--test" in c.args for c in core_system.calls("dnsmasq")), "конфиг не проверен резолвером"
    assert len(_restarts(core_system)) == 1, "не один рестарт на все списки"


def test_the_same_lists_touch_neither_the_config_nor_the_resolver(core_system, core_as, k):
    agent = _prepare(core_as)
    agent.call("route.domains_put", lists=LISTS)
    files = core_system.tree("/etc")
    restarts = len(_restarts(core_system))
    assert agent.call("route.domains_put", lists=tuple(reversed(LISTS))) is False
    assert core_system.tree("/etc") == files and len(_restarts(core_system)) == restarts


@pytest.mark.parametrize("fail", ["test", "restart"])
def test_a_config_the_resolver_refuses_is_failed_and_the_previous_comes_back(core_system, core_as, k, fail):
    agent = _prepare(core_as)
    agent.call("route.domains_put", lists=LISTS[:1])
    files = core_system.tree("/etc")
    if fail == "test":
        core_system.program("dnsmasq", code=1, err="dnsmasq: bad option at line 3\n", has=["--test"])
    else:
        core_system.program("systemctl", code=1, err="Job for dnsmasq.service failed.\n", has=["restart"])
    assert agent.refused("route.domains_put", lists=LISTS).name == "failed"
    assert core_system.tree("/etc") == files, "непринятый конфиг остался на месте"


@pytest.mark.parametrize("pid, ss", [("4242", ""), ("4242", _make.listener(5150)), ("0", _make.listener(4242))],
                         ids=["nothing", "other-process", "no-main-process"])
def test_a_resolver_that_did_not_take_its_address_after_the_restart_is_failed_and_the_previous_comes_back(
        core_system, core_fast, core_as, k, pid, ss):
    """Юнит Type=simple «активен» сразу, отказ привязки приходит позже: без ожидания факта команда ответила бы
    «принято», а пользователи остались бы без DNS до следующей команды."""
    agent = _prepare(core_as)
    agent.call("route.domains_put", lists=LISTS[:1])
    files = core_system.tree("/etc")
    before = len(_restarts(core_system))
    core_system.program("systemctl", out=pid + "\n", args=["show", "-p", "MainPID"])
    core_system.program("ss", out=ss)
    assert agent.refused("route.domains_put", lists=LISTS).name == "failed"
    assert core_system.tree("/etc") == files, "непринятый конфиг остался на месте"
    assert len(_restarts(core_system)) == before + 2, "прежний экземпляр не поднят на прежнем файле"


def test_a_resolver_that_lets_its_address_go_right_after_the_first_look_is_failed(core_system, core_fast, core_as, k):
    """Выход экземпляра после неудачной привязки приходит не сразу: один удачный взгляд — ещё не факт."""
    agent = _prepare(core_as)
    agent.call("route.domains_put", lists=LISTS[:1])
    files = core_system.tree("/etc")
    core_system.answers("ss", {"out": _make.listener(_make.RESOLVER_PID), "err": "", "code": 0},
                        {"out": "", "err": "", "code": 0})
    assert agent.refused("route.domains_put", lists=LISTS).name == "failed"
    assert core_system.tree("/etc") == files


@pytest.mark.parametrize("bad", ["a b.ru", "x.ru/#", "-x.ru", "a" * 64 + ".ru", "*.ru", "x.ru\nserver=1.1.1.1"])
def test_a_domain_out_of_shape_is_invalid_and_nothing_is_written(core_system, core_as, k, bad):
    agent = _prepare(core_as)
    files = core_system.tree("/etc")
    err = agent.refused("route.domains_put", lists=(DomainList("vpn_base", ("ok.ru", bad)),))
    assert err.name == "invalid", err
    assert core_system.tree("/etc") == files and _restarts(core_system) == []


def test_the_lists_land_even_when_the_instance_directory_is_gone(core_system, core_as, k):
    """Каталог дополнений своего экземпляра заводит скрипт резолвера; снесли его руками — списки не пропадают
    отказом записи: каталог заводится, файл ложится, экземпляр перезапускается. Снесён только каталог дополнений:
    без главного файла проверка конфига на хосте отказала бы, и успех теста держался бы на подставной программе."""
    import shutil
    core_system.file(_make.MAIN_CONF, "bind-interfaces\n")
    shutil.rmtree(core_system.path(_make.CONF_D))
    assert core_system.path("/etc/awgbot-dns/dnsmasq.conf").is_file()
    agent = _prepare(core_as)
    assert agent.call("route.domains_put", lists=LISTS) is True
    assert core_system.path(_make.CONF_D + "/awgbot-routing.conf").is_file()
    assert len(_restarts(core_system)) == 1
