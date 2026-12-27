"""`lan`: помощники локальной сети шлюза — списки VPN-транзита, свои списки доменов, записи
сервисов соседних сетей, каталог фидов.

Правки — задания (`Started`), исход — `job.wait` (`Ran`), данные исхода — чтениями модуля.
Помощника нет на диске — `unavailable{why: script}` до задания; идёт задание того же вида —
`busy{why: job}`; правка и полный список своих списков — один вид (`landomain`).

Цена ошибки: домен с дефиса или с пробелом, дошедший до помощника, — опция командной строки
помощника от root; обрезанный список своих доменов — сверка агента прочтёт его как удаление и
снимет домены; итог списков «не прочитан», отданный нулями, — экран покажет «списков нет» при
стоящих списках; правка и полный список разом — два помощника пишут одни файлы dnsmasq.
"""
from __future__ import annotations

import hashlib
import os

import pytest

from awgbot.core.lan._res import VPN_FEED
from awgbot.core.dns.model import SmbService
from awgbot.core.lan.model import DOMAIN_S, DOMAINS, FEED_MAX, FILL_S, LISTS_S

from tests5.core.lan import _make as mk
from tests5.kit.core import contract, outcome

OPS = sorted(contract.ops("lan"))
TABLE = {"domain_edit": ("act", "apply"), "domain_fill": ("act", "apply"), "domain_list": ("read", "apply"),
         "domain_print": ("read", "read"), "domain_result": ("read", "apply"), "domain_sync": ("act", "apply"),
         "feed_put": ("act", "apply"), "lists_refresh": ("act", "apply"), "lists_state": ("read", "read"),
         "resolver_bind": ("read", "read"), "services_put": ("act", "apply")}


@pytest.fixture()
def helpers(core_system, core_gateway):
    mk.install(core_system)
    return core_system


# ── договор ──────────────────────────────────────────────────────────────────
def test_the_module_has_exactly_the_operations_of_the_table():
    """`output` снят: данные исхода — типами."""
    assert set(OPS) == set(TABLE) and "output" not in OPS


@pytest.mark.parametrize("name", OPS)
def test_kind_and_time_class_are_those_of_the_table_and_only_the_agent_calls(name):
    op = f"lan.{name}"
    assert (contract.kind(op), contract.time_class(op)) == TABLE[name]
    assert contract.clients(op) == {"agent"}


@pytest.mark.parametrize("op, cls", [(f"lan.{n}", c) for n in OPS for c in ("cli",)])
def test_a_closed_class_is_denied_and_nothing_runs(core_gateway, core_system, core_as, op, cls):
    opened: list[int] = []

    def fd():
        opened.append(contract.scratch_fd())
        return opened[-1]
    try:
        caller = core_as(cls)
        caller.hello()
        err = caller.refused(op, **contract.sample_args(op, fd=fd))
    finally:
        for f in opened:
            os.close(f)
    outcome.assert_refusal(err, "denied", "class")
    assert core_system.calls() == []


# ── lists_state, lists_refresh ───────────────────────────────────────────────
def test_lists_state_before_any_run_is_empty_not_a_refusal(helpers, core_as):
    got = core_as("agent").call("lan.lists_state")
    assert (got.updated_at, got.domains, got.nets) == (None, 0, 0), got


def test_lists_state_reads_the_summary_of_the_last_run(helpers, core_as):
    helpers.file(mk.STATUS, "updated_at=2026-11-19T12:00:00+00:00\ndomains=120\nnets=45\nrc=0\nsource=channel\n")
    helpers.file(f"{mk.DNSMASQ_D}/{VPN_FEED}", "nftset=/video.example.net/inet#awg_lan#lan_vpn4\n")
    got = core_as("agent").call("lan.lists_state")
    assert (got.updated_at, got.domains, got.nets, got.ok, got.source) == \
        ("2026-11-19T12:00:00+00:00", 120, 45, True, "channel"), got


def test_without_the_feed_on_disk_there_are_no_domains(helpers, core_as):
    """Выключение VPN-транзита стирает фид, а итог прогона остаётся: прежнее число доменов — неправда."""
    helpers.file(mk.STATUS, "updated_at=2026-11-19T12:00:00+00:00\ndomains=120\nnets=45\nrc=0\nsource=channel\n")
    got = core_as("agent").call("lan.lists_state")
    assert (got.domains, got.nets) == (0, 45), got


def test_lists_state_of_a_partly_failed_run_is_not_ok(helpers, core_as):
    helpers.file(mk.STATUS, "updated_at=2026-11-19T12:00:00+00:00\ndomains=120\nnets=45\nrc=1\nsource=net\n")
    got = core_as("agent").call("lan.lists_state")
    assert (got.ok, got.source) == (False, "net"), got


def test_lists_state_of_an_unreadable_summary_is_failed_read(helpers, core_as):
    helpers.unreadable(mk.STATUS)
    outcome.assert_refusal(core_as("agent").refused("lan.lists_state"), "failed", "read")


def test_lists_state_says_whether_the_lists_helper_is_on_disk_at_every_read(core_system, core_gateway, core_as):
    """Помощника списков нет — фиды применить нечем, ни свои, ни из канала: признак — каждым чтением по диску, а не
    по памяти о провале последнего задания (помощник вернули — признак вернулся сразу)."""
    agent = core_as("agent")
    assert agent.call("lan.lists_state").lists_helper is False
    mk.install(core_system, mk.LISTS)
    assert agent.call("lan.lists_state").lists_helper is True
    (core_system.path(f"{mk.SBIN}/{mk.LISTS}")).unlink()
    assert agent.call("lan.lists_state").lists_helper is False


def test_lists_refresh_is_a_job_whose_outcome_is_done(helpers, core_as):
    mk.answer(helpers, mk.LISTS)
    agent = core_as("agent")
    job = agent.call("lan.lists_refresh", from_feed=False).job
    outcome.assert_ran(mk.wait_job(agent, job, "lanlists", LISTS_S), "ok", how="done")
    assert len(helpers.calls(mk.LISTS)) == 1


def test_lists_refresh_from_the_feed_tells_the_helper_the_feed_directory(helpers, core_as):
    mk.answer(helpers, mk.LISTS)
    agent = core_as("agent")
    job = agent.call("lan.lists_refresh", from_feed=True).job
    mk.wait_job(agent, job, "lanlists", LISTS_S)
    plain = agent.call("lan.lists_refresh", from_feed=False).job
    mk.wait_job(agent, plain, "lanlists", LISTS_S)
    fed, net = helpers.calls(mk.LISTS)
    seen = lambda c: " ".join(c.argv) + "\n" + "\n".join(f"{k}={v}" for k, v in c.env.items())   # noqa: E731
    assert mk.FEEDS in seen(fed) and mk.FEEDS not in seen(net), "каталог фидов назван не только по просьбе"


@pytest.mark.parametrize("why", ["lists_busy", "untouched", "feed_absent", "nets_fetch", "write_reverted",
                                 "dnsmasq_test", "dnsmasq_down", "nft_rejected", "state_write"])
def test_a_refusal_of_the_lists_helper_is_the_code_of_its_first_failing_part(helpers, core_as, why):
    mk.answer(helpers, mk.LISTS, err=f"ОШИБКА[{why}]: слова\nОШИБКА[nets_absent]: позже\n", code=1)
    agent = core_as("agent")
    job = agent.call("lan.lists_refresh", from_feed=False).job
    outcome.assert_ran(mk.wait_job(agent, job, "lanlists", LISTS_S), "refused", why=why)


def test_a_missing_helper_is_unavailable_before_any_job(core_gateway, core_system, core_as):
    err = core_as("agent").refused("lan.lists_refresh", from_feed=False)
    outcome.assert_refusal(err, "unavailable", "script")
    assert core_as("agent").call("job.running") == ()


def test_a_second_job_of_the_same_kind_is_busy_and_other_kinds_go_alongside(helpers, core_as):
    mk.answer(helpers, mk.LISTS, gate="lists")
    mk.answer(helpers, mk.DOMAIN, out="свои списки без изменений\n")
    agent = core_as("agent")
    job = agent.call("lan.lists_refresh", from_feed=False).job
    helpers.wait_started(mk.LISTS)
    try:
        outcome.assert_refusal(agent.refused("lan.lists_refresh", from_feed=True), "busy", "job", kind="lanlists")
        other = agent.call("lan.domain_fill", domains=("example.org",)).job
        mk.wait_job(agent, other, "lanfill", FILL_S)
    finally:
        helpers.open_gate("lists")
    mk.wait_job(agent, job, "lanlists", LISTS_S)


# ── feed_put ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", ["domains.lst", "nets.lst"])
def test_a_feed_lands_in_the_feed_directory_whole(helpers, core_as, name):
    data = b"example.org\nexample.net\n" if name == "domains.lst" else b"192.0.2.0/24\n198.51.100.0/24\n"
    fd = contract.scratch_fd(data)
    try:
        assert core_as("agent").call("lan.feed_put", name=name, data=fd) is None
    finally:
        os.close(fd)
    assert helpers.read(f"{mk.FEEDS}/{name}") == data
    leftovers = sorted(os.listdir(helpers.path(mk.FEEDS)))
    assert leftovers == [name], f"рядом с фидом остался временный файл: {leftovers}"


def test_a_feed_over_the_limit_is_limit_file_and_writes_nothing(helpers, core_as):
    import tempfile
    with tempfile.TemporaryFile() as f:
        f.truncate(FEED_MAX + 1)
        fd = os.dup(f.fileno())
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        outcome.assert_refusal(core_as("agent").refused("lan.feed_put", name="nets.lst", data=fd), "limit", "file")
    finally:
        os.close(fd)
    assert not helpers.exists(f"{mk.FEEDS}/nets.lst")


def _holders(path) -> list[int]:
    """Открытые дескрипторы процесса на файл `path` (служба хоста стенда — в том же процессе)."""
    want = os.stat(path)
    out = []
    for name in os.listdir("/dev/fd"):
        try:
            got = os.fstat(int(name))
        except OSError:
            continue
        if (got.st_dev, got.st_ino) == (want.st_dev, want.st_ino):
            out.append(int(name))
    return out


@pytest.mark.parametrize("size, code", [(12, None), (FEED_MAX + 1, "limit")])
def test_the_host_service_closes_the_feed_descriptor_it_took(helpers, core_as, tmp_path, size, code):
    src = tmp_path / "feed.lst"
    with open(src, "wb") as f:
        f.write(b"example.org\n")
        f.truncate(size)
    fd = os.open(src, os.O_RDONLY)
    try:
        if code is None:
            assert core_as("agent").call("lan.feed_put", name="domains.lst", data=fd) is None
        else:
            assert core_as("agent").refused("lan.feed_put", name="domains.lst", data=fd).name == code
    finally:
        os.close(fd)
    assert _holders(src) == [], "служба хоста держит принятый дескриптор фида"


def test_a_feed_that_cannot_be_written_is_failed_write(helpers, core_as):
    helpers.file(mk.FEEDS, b"not a directory\n")          # на месте каталога — файл: запись не удаётся и от root
    fd = contract.scratch_fd(b"example.org\n")
    try:
        outcome.assert_refusal(core_as("agent").refused("lan.feed_put", name="domains.lst", data=fd), "failed",
                               "write")
    finally:
        os.close(fd)


def test_a_feed_from_a_pipe_is_invalid_fd_kind(helpers, core_as):
    r, w = os.pipe()
    os.close(w)
    try:
        err = core_as("agent").refused("lan.feed_put", name="domains.lst", data=r)
    finally:
        os.close(r)
    assert err.name == "invalid", err


# ── свои списки ──────────────────────────────────────────────────────────────
EDIT_OUT = ("example.org: добавлен\nexample.net: уже в списке\nnotadomain: не похоже на домен, пропущен\n"
            "свои списки: 2 в туннель, 1 напрямую\n  example.org → 2 адрес(а) в наборе lan_vpn4\n")


def test_domain_edit_is_a_job_and_its_result_names_each_domain(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, out=EDIT_OUT)
    agent = core_as("agent")
    job = agent.call("lan.domain_edit", cmd="add", domains=("example.org", "example.net", "notadomain")).job
    outcome.assert_ran(mk.wait_job(agent, job, "landomain", DOMAIN_S), "ok", how="done")
    res = agent.call("lan.domain_result", job=job)
    assert {(i.domain, i.outcome) for i in res.items} == {("example.org", "added"), ("example.net", "present"),
                                                          ("notadomain", "not_domain")}, res
    assert (res.vpn, res.ru, res.changed) == (2, 1, True), res
    assert [(f.domain, f.set, f.addrs) for f in res.filled] == [("example.org", "vpn", 2)], res


def test_domain_edit_without_changes_is_same(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, out="example.net: уже в списке\nсвои списки без изменений\n")
    agent = core_as("agent")
    job = agent.call("lan.domain_edit", cmd="add", domains=("example.net",)).job
    outcome.assert_ran(mk.wait_job(agent, job, "landomain", DOMAIN_S), "ok", how="same")
    assert agent.call("lan.domain_result", job=job).changed is False


@pytest.mark.parametrize("why", ["lists_busy", "untouched", "write_reverted", "dnsmasq_test", "dnsmasq_down"])
def test_a_refusal_of_the_own_lists_helper_is_its_code(helpers, core_as, why):
    mk.answer(helpers, mk.DOMAIN, err=f"ОШИБКА[{why}]: слова\n", code=1)
    agent = core_as("agent")
    job = agent.call("lan.domain_edit", cmd="del", domains=("example.org",)).job
    outcome.assert_ran(mk.wait_job(agent, job, "landomain", DOMAIN_S), "refused", why=why)


def test_an_unfilled_set_is_a_warning_of_an_applied_edit(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, out="example.org: добавлен\n",
              err="ВНИМАНИЕ[fill_skipped]: набор не тронут; списки применены\n", code=0)
    agent = core_as("agent")
    job = agent.call("lan.domain_edit", cmd="add", domains=("example.org",)).job
    outcome.assert_ran(mk.wait_job(agent, job, "landomain", DOMAIN_S), "ok", warns=("fill_skipped",))


@pytest.mark.parametrize("domain", ["-rf.example.org", "example .org", "exa;mple.org", "example.org\nx"])
def test_a_domain_that_could_read_as_an_option_or_carry_more_never_reaches_the_helper(helpers, core_as, domain):
    err = core_as("agent").refused("lan.domain_edit", cmd="add", domains=(domain,))
    assert err.name == "invalid", err
    assert helpers.calls(mk.DOMAIN) == [] and core_as("agent").call("job.running") == ()


def test_an_edit_and_a_full_list_do_not_go_at_once(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, gate="edit", out="свои списки без изменений\n")
    agent = core_as("agent")
    job = agent.call("lan.domain_edit", cmd="add", domains=("example.org",)).job
    helpers.wait_started(mk.DOMAIN)
    try:
        err = agent.refused("lan.domain_sync", vpn=("example.org",), ru=())
        outcome.assert_refusal(err, "busy", "job", kind="landomain")
    finally:
        helpers.open_gate("edit")
    mk.wait_job(agent, job, "landomain", DOMAIN_S)


def test_domain_sync_takes_both_sets_and_refuses_a_domain_in_both(helpers, core_as):
    agent = core_as("agent")
    err = agent.refused("lan.domain_sync", vpn=("example.org",), ru=("example.org",))
    outcome.assert_refusal(err, "invalid", "duplicate")
    mk.answer(helpers, mk.DOMAIN, out="свои списки: 1 в туннель, 1 напрямую\n")
    job = agent.call("lan.domain_sync", vpn=("example.org",), ru=("example.net",)).job
    outcome.assert_ran(mk.wait_job(agent, job, "landomain", DOMAIN_S), "ok")


def test_domain_sync_over_the_canon_in_sum_is_limit_domains(helpers, core_as):
    vpn = tuple(f"v{n}.example.org" for n in range(DOMAINS // 2 + 1))
    ru = tuple(f"r{n}.example.org" for n in range(DOMAINS // 2 + 1))
    outcome.assert_refusal(core_as("agent").refused("lan.domain_sync", vpn=vpn, ru=ru), "limit", "domains")
    assert helpers.calls(mk.DOMAIN) == []


def test_domain_sync_refused_as_out_of_shape_is_sync_shape(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, err="ОШИБКА[sync_shape]: строка не вида vpn/ru\n", code=2)
    agent = core_as("agent")
    job = agent.call("lan.domain_sync", vpn=("example.org",), ru=()).job
    outcome.assert_ran(mk.wait_job(agent, job, "landomain", DOMAIN_S), "refused", why="sync_shape")


@pytest.mark.parametrize("job", ["0" * 16, "a" * 16])
def test_domain_result_of_an_unknown_job_is_invalid_unknown(helpers, core_as, job):
    outcome.assert_refusal(core_as("agent").refused("lan.domain_result", job=job), "invalid", "unknown", path="job")


def test_domain_result_of_a_job_of_another_kind_is_invalid_unknown(helpers, core_as):
    mk.answer(helpers, mk.LISTS)
    agent = core_as("agent")
    job = agent.call("lan.lists_refresh", from_feed=False).job
    mk.wait_job(agent, job, "lanlists", LISTS_S)
    outcome.assert_refusal(agent.refused("lan.domain_result", job=job), "invalid", "unknown", path="job")


def test_domain_list_gives_both_lists(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, out="vpn example.org\nvpn example.com\nru example.net\n")
    got = core_as("agent").call("lan.domain_list")
    assert (set(got.vpn), set(got.ru)) == ({"example.org", "example.com"}, {"example.net"}), got


def test_domain_list_longer_than_the_canon_is_limit_not_a_cut_list(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, out="".join(f"vpn d{n}.example.org\n" for n in range(DOMAINS + 1)))
    outcome.assert_refusal(core_as("agent").refused("lan.domain_list"), "limit", "domains")


def test_domain_print_is_a_sha256_and_stable_without_files(helpers, core_as):
    agent = core_as("agent")
    first, second = agent.call("lan.domain_print"), agent.call("lan.domain_print")
    assert first == second, (first, second)
    assert len(first.digest) == 64 and all(c in "0123456789abcdef" for c in first.digest), first


def test_domain_print_without_files_says_no_files_not_empty_lists(helpers, core_as):
    """Файлов нет — признаки `False`, на месте каждого в отпечатке «-»: отпечаток не совпадает с отпечатком пустых
    файлов (отсутствие файла — не удаление записей)."""
    agent = core_as("agent")
    absent = agent.call("lan.domain_print")
    assert (absent.vpn, absent.ru) == (False, False), absent
    assert absent.digest == hashlib.sha256(b"-\0-\0").hexdigest(), absent
    helpers.file(f"{mk.DNSMASQ_D}/{mk.OWN_VPN}", "")
    helpers.file(f"{mk.DNSMASQ_D}/{mk.OWN_RU}", "")
    empty = agent.call("lan.domain_print")
    assert (empty.vpn, empty.ru) == (True, True) and empty.digest != absent.digest, empty


def test_domain_print_tells_each_missing_file_apart(helpers, core_as):
    """Нет одного из двух файлов — признак только у него: по одному отпечатку это неотличимо от правки."""
    helpers.file(f"{mk.DNSMASQ_D}/{mk.OWN_VPN}", "nftset=/example.org/4#inet#awg_lan#lan_vpn4\n")
    got = core_as("agent").call("lan.domain_print")
    assert (got.vpn, got.ru) == (True, False), got
    helpers.remove(f"{mk.DNSMASQ_D}/{mk.OWN_VPN}")
    helpers.file(f"{mk.DNSMASQ_D}/{mk.OWN_RU}", "")
    got = core_as("agent").call("lan.domain_print")
    assert (got.vpn, got.ru) == (False, True), got


def test_domain_print_follows_the_content_of_the_files(helpers, core_as):
    agent = core_as("agent")
    helpers.file(f"{mk.DNSMASQ_D}/{mk.OWN_VPN}", "nftset=/example.org/4#inet#awg_lan#lan_vpn4\n")
    helpers.file(f"{mk.DNSMASQ_D}/{mk.OWN_RU}", "")
    before = agent.call("lan.domain_print")
    want = hashlib.sha256(b"nftset=/example.org/4#inet#awg_lan#lan_vpn4\n\0\0").hexdigest()
    assert before.digest == want, before
    helpers.file(f"{mk.DNSMASQ_D}/{mk.OWN_VPN}", "nftset=/example.com/4#inet#awg_lan#lan_vpn4\n")
    assert agent.call("lan.domain_print").digest != before.digest, "правка файла не сменила отпечаток"


def test_an_unreadable_own_file_is_present_with_a_dash_in_the_print(helpers, core_as):
    """Файл есть, а не прочитан, — он есть (не «файлов нет»), на его месте в отпечатке «-»."""
    helpers.file(f"{mk.DNSMASQ_D}/{mk.OWN_RU}", "")
    helpers.unreadable(f"{mk.DNSMASQ_D}/{mk.OWN_VPN}")
    got = core_as("agent").call("lan.domain_print")
    assert (got.vpn, got.ru) == (True, True), got
    assert got.digest == hashlib.sha256(b"-\0\0").hexdigest(), got


def test_domain_fill_is_a_lanfill_job(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, out="  example.org → 2 адрес(а) в наборе lan_vpn4\n")
    agent = core_as("agent")
    job = agent.call("lan.domain_fill", domains=("example.org",)).job
    outcome.assert_ran(mk.wait_job(agent, job, "lanfill", FILL_S), "ok", how="done")


def test_domain_fill_refused_is_untouched(helpers, core_as):
    mk.answer(helpers, mk.DOMAIN, err="ОШИБКА[untouched]: набор не тронут\n", code=1)
    agent = core_as("agent")
    job = agent.call("lan.domain_fill", domains=("example.org",)).job
    outcome.assert_ran(mk.wait_job(agent, job, "lanfill", FILL_S), "refused", why="untouched")


# ── services_put ─────────────────────────────────────────────────────────────
SVC = SmbService(name="Media Share", host="nas", addr="192.0.2.20", port=445)


def test_services_put_is_a_lansvc_job_and_the_records_reach_the_helper(helpers, core_as):
    mk.answer(helpers, mk.SERVICES, out="записи SMB применены: 1\n")
    agent = core_as("agent")
    job = agent.call("lan.services_put", services=(SVC,), nets=("192.0.2.0/24",)).job
    outcome.assert_ran(mk.wait_job(agent, job, "lansvc", DOMAIN_S), "ok", how="done")
    assert len(helpers.calls(mk.SERVICES)) == 1


def test_services_put_without_changes_is_same(helpers, core_as):
    mk.answer(helpers, mk.SERVICES, out="записи SMB без изменений\n")
    agent = core_as("agent")
    job = agent.call("lan.services_put", services=(SVC,), nets=("192.0.2.0/24",)).job
    outcome.assert_ran(mk.wait_job(agent, job, "lansvc", DOMAIN_S), "ok", how="same")


@pytest.mark.parametrize("bad", [
    (SmbService(name=" lead", host="nas", addr="192.0.2.20", port=445),),
    (SmbService(name="Share", host="NAS", addr="192.0.2.20", port=445),),
    (SmbService(name="Share;rm", host="nas", addr="192.0.2.20", port=445),),
    (SVC, SmbService(name="Other", host="nas2", addr="192.0.2.20", port=445))])
def test_a_record_out_of_shape_or_two_on_one_address_and_port_are_invalid(helpers, core_as, bad):
    err = core_as("agent").refused("lan.services_put", services=bad, nets=())
    assert err.name == "invalid", err
    assert helpers.calls(mk.SERVICES) == []


@pytest.mark.parametrize("why", ["lists_busy", "untouched", "svc_empty", "svc_whitelist", "write_reverted",
                                 "dnsmasq_test", "dnsmasq_down"])
def test_a_refusal_of_the_services_helper_is_its_code(helpers, core_as, why):
    mk.answer(helpers, mk.SERVICES, err=f"ОШИБКА[{why}]: слова\n", code=1)
    agent = core_as("agent")
    job = agent.call("lan.services_put", services=(), nets=()).job
    outcome.assert_ran(mk.wait_job(agent, job, "lansvc", DOMAIN_S), "refused", why=why)
