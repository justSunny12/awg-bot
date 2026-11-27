"""Класс клиента по тому, кого назвало ядро (`core/dispatch.py::classify`): юнит процесса — по
его контрольной группе в `/proc` корня хоста — решает раньше uid.

Цена ошибки: процесс открытия резерва, получивший класс по uid, — песочница с правами агента;
гостевой экземпляр с классом — чужие данные над хостом; процесс части бота с классом —
команды root мимо агента; агент от root — терминал и агент неразличимы.
"""
from __future__ import annotations

import pytest

from awgbot.core import dispatch
from awgbot.proto.transport.fds import Cred

AGENT = 4100
PID = 31337


def _cgroup(system, unit):
    system.file(f"/proc/{PID}/cgroup", f"0::/system.slice/{unit}\n" if unit else "0::/\n", 0o444)


def _classify(system, cred):
    unit = lambda pid: dispatch.unit_of(pid, root=str(system.root))   # noqa: E731
    return dispatch.classify(AGENT, unit=unit)(cred)


@pytest.mark.parametrize("unit, uid, want", [
    ("awg-bot-rsvopen-ab12.service", 0, None),          # класса процесса открытия у службы хоста нет
    ("awg-bot-rsvopen-ab12.service", AGENT, None),
    ("awg-bot-guest.service", AGENT, None),               # гостевой экземпляр — без класса и с uid агента
    ("awg-bot-guest-dns.service", 0, None),
    ("awg-bot.service", 4200, None),                       # процесс части бота — без класса
    ("awg-agent.service", AGENT, "agent"),
    ("session-4.scope", 0, "cli"),                        # root из терминала
    ("session-5.scope", 1000, None),                      # прочие пользователи — без класса
    ("", AGENT, "agent"),
])
def test_the_unit_decides_before_the_uid(core_system, unit, uid, want):
    _cgroup(core_system, unit)
    assert _classify(core_system, Cred(uid=uid, gid=uid, pid=PID)) == want


def test_the_unit_is_the_first_service_from_the_root_not_a_nested_group_the_process_chose(core_system):
    core_system.file(f"/proc/{PID}/cgroup", "0::/system.slice/awg-bot-guest.service/awg-bot-rsvopen-x.service\n",
                     0o444)
    assert _classify(core_system, Cred(uid=0, gid=0, pid=PID)) is None


def test_without_a_pid_the_class_is_by_uid(core_system):
    assert _classify(core_system, Cred(uid=AGENT, gid=AGENT, pid=0)) == "agent"
    assert _classify(core_system, Cred(uid=0, gid=0, pid=0)) == "cli"


def test_the_cgroup_is_read_under_the_root_of_the_host(core_system):
    _cgroup(core_system, "awg-bot-rsvopen-ab12.service")
    assert dispatch.unit_of(PID, root=str(core_system.root)) == "awg-bot-rsvopen-ab12.service"


def test_the_agent_user_is_never_root():
    with pytest.raises(ValueError):
        dispatch.classify(0)


@pytest.mark.parametrize("uid", [0, AGENT])
def test_a_process_gone_before_its_group_was_read_gets_no_class(core_system, uid):
    """Процесс назван ядром, а его группы уже нет (подключился, отдал сокет потомку и вышел):
    юнит не узнать, и класс по одному uid не выдаётся — иначе root из чужого юнита стал бы
    терминалом."""
    core_system.dir("/proc/self")                              # хост с /proc: группу узнать есть где
    assert dispatch.unit_of(PID, root=str(core_system.root)) == dispatch.UNREAD
    assert _classify(core_system, Cred(uid=uid, gid=uid, pid=PID)) is None


def test_a_group_that_does_not_read_gets_no_class(core_system):
    core_system.dir("/proc/self")
    core_system.unreadable(f"/proc/{PID}/cgroup")
    assert _classify(core_system, Cred(uid=0, gid=0, pid=PID)) is None


def test_a_group_without_a_unit_still_goes_by_the_uid(core_system):
    """Группа прочитана, юнита в ней нет — это не «не узнать»: класс по uid, как и прежде."""
    core_system.dir("/proc/self")
    _cgroup(core_system, "")
    assert _classify(core_system, Cred(uid=AGENT, gid=AGENT, pid=PID)) == "agent"


def test_a_host_without_proc_classifies_by_the_uid(core_system):
    """Узнать юнит негде (не Linux, стенд без /proc) — класс по uid."""
    assert dispatch.unit_of(PID, root=str(core_system.root)) is None
    assert _classify(core_system, Cred(uid=0, gid=0, pid=PID)) == "cli"
