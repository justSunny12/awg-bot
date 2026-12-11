"""`lan`: итог правки своих списков по строкам помощника, как он их печатает.

Правка доменами строки «без изменений» не печатает: ни один домен не добавлен и не убран — это
она и есть (`same`, `changed=False`); счёта списков после неё нет — он берётся из файлов своих
списков. Полный список печатает счёт и строки «+ домен (…)» — доменами итога они не считаются.
Домен в строке бывает моноширинным; строка наполнения называет набор — `vpn` или `ru`.

Цена ошибки: «изменено» при нетронутых списках — агент перезапускает сверку и шлёт «свои списки
обновлены» на каждое повторное «добавить»; нулевой счёт после правки — экран «своих списков нет»
при стоящих списках.
"""
from __future__ import annotations

import pytest

from awgbot.core.lan.model import DOMAIN_S

from tests5.core.lan import _make as mk
from tests5.kit.core import outcome

VPN_FILE = "/etc/awg-gw/dns/conf.d/awg-gw-vpn-user.conf"
RU_FILE = "/etc/awg-gw/dns/conf.d/awg-gw-ru-user.conf"


@pytest.fixture()
def helpers(core_system, core_gateway):
    mk.install(core_system)
    return core_system


def _edit(helpers, core_as, out, cmd="add", domains=("example.org",)):
    mk.answer(helpers, mk.DOMAIN, out=out)
    agent = core_as("agent")
    job = agent.call("lan.domain_edit", cmd=cmd, domains=domains).job
    return mk.wait_job(agent, job, "landomain", DOMAIN_S), agent.call("lan.domain_result", job=job)


def test_an_add_of_a_present_domain_is_same_without_the_unchanged_line(helpers, core_as):
    ran, res = _edit(helpers, core_as, "example.org: уже в списке\n")
    outcome.assert_ran(ran, "ok", how="same")
    assert res.changed is False and [(i.domain, i.outcome) for i in res.items] == [("example.org", "present")]


def test_a_del_of_an_absent_domain_is_same(helpers, core_as):
    ran, res = _edit(helpers, core_as, "example.org: в списках нет\n", cmd="del")
    outcome.assert_ran(ran, "ok", how="same")
    assert [(i.domain, i.outcome) for i in res.items] == [("example.org", "absent")]


def test_a_removed_domain_is_done_and_the_count_comes_from_the_list_files(helpers, core_as):
    helpers.file(VPN_FILE, "nftset=/example.net/inet#awg_lan#lan_vpn4\nnftset=/example.com/inet#awg_lan#lan_vpn4\n")
    helpers.file(RU_FILE, "nftset=/example.ru/inet#awg_lan#lan_ru4\n")
    ran, res = _edit(helpers, core_as, "example.org: убран\n", cmd="del")
    outcome.assert_ran(ran, "ok", how="done")
    assert (res.changed, res.vpn, res.ru) == (True, 2, 1), res
    assert [(i.domain, i.outcome) for i in res.items] == [("example.org", "removed")]


def test_a_domain_in_monospace_and_a_fill_of_the_direct_set_are_read(helpers, core_as):
    out = ("<code>example.org</code>: добавлен\n<code>example.net</code>: это адрес самого сервера AWG — "
           "в туннель его не направить\n  example.org → 3 адрес(а) в наборе lan_ru4\n")
    ran, res = _edit(helpers, core_as, out, cmd="ru", domains=("example.org", "example.net"))
    outcome.assert_ran(ran, "ok", how="done")
    assert {(i.domain, i.outcome) for i in res.items} == {("example.org", "added"), ("example.net", "server")}
    assert [(f.domain, f.set, f.addrs) for f in res.filled] == [("example.org", "ru", 3)], res


def test_a_full_list_gives_its_count_and_its_plus_lines_are_not_items(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, out="+ example.org (в туннель)\n− example.com\n"
                                      "свои списки: 1 в туннель, 0 напрямую\n")
    agent = core_as("agent")
    job = agent.call("lan.domain_sync", vpn=("example.org",), ru=()).job
    outcome.assert_ran(mk.wait_job(agent, job, "landomain", DOMAIN_S), "ok", how="done")
    res = agent.call("lan.domain_result", job=job)
    assert (res.items, res.vpn, res.ru, res.changed) == ((), 1, 0, True), res


def test_a_full_list_without_changes_is_same(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, out="свои списки без изменений\n")
    agent = core_as("agent")
    job = agent.call("lan.domain_sync", vpn=("example.org",), ru=()).job
    outcome.assert_ran(mk.wait_job(agent, job, "landomain", DOMAIN_S), "ok", how="same")
    assert agent.call("lan.domain_result", job=job).changed is False
