"""Установка пакетов гостевой зоны (infra/rsvzone.install_tools): apt-get
запускает core заданием `apt` (`zone.install_tools`, итог — `job.wait`);
здесь — core прежнего процесса над подставным хостом, настоящий пакетный
менеджер не запускается.

Цена ошибки: без dnsmasq резолвер зоны не поднимется, без conntrack хвост
соединений после возврата не сбросится — резерв «готов», а принять пользователей
второго сервера не может. Установка, молча проглотившая отказ apt-get, —
админ узнаёт об этом в день аварии; установка, спросившая что-то у терминала
(без DEBIAN_FRONTEND=noninteractive), — бот висит до таймаута; установка
чужих имён из списка — бот ставит на сервер что попало.
"""
from __future__ import annotations

import pytest

from awgbot.core.os.host import Done
from awgbot.core.zone import ops as Z
from awgbot.infra import rsvzone
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

# настоящая функция — до автоподмены conftest (она не даёт тестам звать apt-get)
_install_tools = rsvzone.install_tools

FAIL_OUT = "Reading package lists...\n"
FAIL_ERR = "E: Unable to locate package dnsmasq\nE: Unable to locate package conntrack\n"


@pytest.fixture()
def apt(core_inproc):
    """apt-get на подставном хосте core: по умолчанию всё удаётся; журнал — его запуски."""
    core_inproc.host.on(("apt-get",), Done(0, "", ""))
    core_inproc.apt = lambda: [e for e in core_inproc.host.events if e.kind == "run" and e.argv[0] == "apt-get"]
    return core_inproc


def test_both_zone_tools_are_installed_after_a_lists_update_without_questions(apt):
    """Норма: наличие apt-get, списки обновлены, затем установка ровно двух
    пакетов зоны, без вопросов терминалу и без рекомендуемых пакетов; ответ —
    что поставлено, после итога задания."""
    assert _install_tools(["dnsmasq", "conntrack"]) == "dnsmasq conntrack"
    calls = apt.apt()
    assert [c.argv for c in calls] == [("apt-get", "--version"), ("apt-get", "-q", "update"),
                                       ("apt-get", "-q", "-y", "--no-install-recommends", "install", "dnsmasq",
                                        "conntrack")], [c.argv for c in calls]
    assert all(c.env == {"DEBIAN_FRONTEND": "noninteractive"} for c in calls[1:]), \
        f"apt-get без DEBIAN_FRONTEND=noninteractive может ждать ответа в терминале: {[c.env for c in calls]}"
    assert apt.calls[0] == "zone.install_tools" and "job.wait" in apt.calls, apt.calls


def test_names_outside_the_zone_tools_are_never_installed(apt):
    """Список приходит из плана зоны; чужое имя в нём не превращается в
    установку постороннего пакета."""
    assert _install_tools(["dnsmasq", "curl", "../../evil"]) == "dnsmasq"
    last = apt.apt()[-1].argv
    assert last[-2:] == ("install", "dnsmasq") and "curl" not in last and "../../evil" not in last, last


@pytest.mark.parametrize("names", [[], ["curl"]])
def test_nothing_to_install_runs_no_apt_get_at_all(apt, names):
    assert _install_tools(names) == ""
    assert apt.apt() == [] and apt.calls == [], "пустой список — а core всё равно спрошен"


def test_a_failed_install_is_a_zone_error_with_the_tail_of_apt_output(apt):
    """Отказ apt-get — ZoneError с последними строками его вывода: эту причину
    админ получит в уведомлении."""
    apt.host.on(("apt-get", "-q", "-y"), Done(100, FAIL_OUT, FAIL_ERR))
    with pytest.raises(rsvzone.ZoneError) as e:
        _install_tools(["dnsmasq", "conntrack"])
    msg = str(e.value)
    assert "Unable to locate package conntrack" in msg and "списки пакетов не обновились" not in msg, msg


def test_a_failed_lists_update_does_not_stop_the_install(apt):
    """Обновление списков — попытка: кэш мог быть свежим, установка решает сама."""
    apt.host.on(("apt-get", "-q", "update"), Done(100, "", "E: списки не скачались"))
    assert _install_tools(["conntrack"]) == "conntrack"
    assert apt.apt()[-1].argv[-2:] == ("install", "conntrack"), [c.argv for c in apt.apt()]


def test_a_failed_update_and_install_says_both(apt):
    apt.host.on(("apt-get", "-q", "update"), Done(100, "", "E: списки не скачались"))
    apt.host.on(("apt-get", "-q", "-y"), Done(100, FAIL_OUT, FAIL_ERR))
    with pytest.raises(rsvzone.ZoneError, match=r"списки пакетов не обновились \(apt-get update\)"):
        _install_tools(["conntrack"])


def test_without_apt_get_the_error_says_what_to_install_by_hand(apt):
    """Не Debian/Ubuntu: внятная причина с именами пакетов, а не отказ core
    кодовым словом; задание не заводится."""
    apt.host.on(("apt-get",), ApiError("unavailable", {"cmd": "apt-get"}))
    with pytest.raises(rsvzone.ZoneError) as e:
        _install_tools(["dnsmasq", "conntrack"])
    assert str(e.value) == "нет apt-get — поставь руками: dnsmasq conntrack", str(e.value)
    assert "job.wait" not in apt.calls


def test_a_hanging_install_ends_by_the_timeout_as_a_zone_error(apt):
    """apt-get завис (замок dpkg, медленное зеркало) — не вечное ожидание в
    фоне, а ZoneError по сроку хоста (15 минут установки)."""
    apt.host.on(("apt-get", "-q", "-y"), ApiError("failed", {"cmd": "apt-get", "why": "timeout", "tail": ""}))
    with pytest.raises(rsvzone.ZoneError):
        _install_tools(["dnsmasq"])
    assert apt.apt()[-1].timeout == Z.APT_S == 900


@pytest.mark.parametrize("answer", [Done(100, FAIL_OUT, FAIL_ERR),
                                    ApiError("failed", {"cmd": "apt-get", "why": "timeout", "tail": ""})],
                         ids=["install-failed", "install-hangs"])
def test_an_apt_failure_names_apt_get_for_the_admin(apt, answer):
    """Причина уходит админу уведомлением: в ней должно быть видно, что не
    справился apt-get (прежде — «apt-get: …» и «apt-get не запустился: …»), а
    не голый хвост «E: …» или кодовое слово «timeout»."""
    apt.host.on(("apt-get", "-q", "-y"), answer)
    with pytest.raises(rsvzone.ZoneError) as e:
        _install_tools(["dnsmasq", "conntrack"])
    assert "apt-get" in str(e.value), str(e.value)
