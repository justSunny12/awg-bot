"""Чтения зоны и файлы гостя: `state`, `live`, `plan`, `iface_show`, `guest_sizes`, `guest_get`,
`guest_put`; стороны постоянных линков слотов в зоне: `link_put`, `link_del`.

Цена ошибки: нечитаемое состояние зоны, принятое за «зону не поднимали», — сверка файервола
снимает правила гостевой зоны под живым гостем, пользователи второй стороны теряют VPN;
пиры, «прочитанные» пустыми при отказе программы, — такт резерва решает, что клон молчит;
файл гостя, прочитанный по ссылке, которую подложил гость, — агент хоста читает руками root
чужой файл; закладка по ссылке при записи — гость пишет от root куда угодно; конфиг линка
не 0600 — ключ линка шлюза читает любой.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.zone.model import GuestSizes, ZoneState

from tests5.core.zone import _make as mk
from tests5.kit.core import contract, outcome


@pytest.fixture()
def zone(core_system):
    mk.install(core_system)
    return core_system


# ── state ────────────────────────────────────────────────────────────────────
def test_a_zone_never_raised_reads_as_empty_not_as_a_refusal(zone, core_as):
    got = core_as("agent").call("zone.state")
    assert isinstance(got, ZoneState) and got.phase == "" and got.zone is False and got.iface is None, got
    assert zone.calls() == [], "состояние зоны читается файлом, без программ"


def test_the_state_written_by_the_script_is_read_by_type(zone, core_as):
    mk.state_file(zone, phase="serving", iface="awg0", zone_cidr="192.0.2.0/30")
    got = core_as("cli").call("zone.state")
    assert (got.phase, got.iface, got.zone_cidr) == ("serving", "awg0", "192.0.2.0/30"), got
    assert zone.calls() == []


@pytest.mark.parametrize("said, want", [("kernel", "kernel"), ("pool", "pool"), ("bad_pool", "bad_pool"),
                                        ("", ""), ("DUMMY", "")])
def test_why_the_clones_go_masqueraded_is_the_word_of_the_script(zone, core_as, said, want):
    """Маскарад вместо блоков: ядро отвергло блоки, пул не разобран, пул не вмещает подсети —
    три разные причины для журнала агента; слово вне перечня — без причины."""
    mk.state_file(zone, phase="taking", netmap="", netmap_why=said)
    assert core_as("agent").call("zone.state").netmap_why == want


@pytest.mark.parametrize("kind", ["unreadable", "garbage", "not_an_object"])
def test_a_state_file_that_cannot_be_read_is_failed_read_not_no_zone(zone, core_as, kind):
    if kind == "unreadable":
        zone.unreadable(mk.STATE)
    else:
        zone.file(mk.STATE, "{не json" if kind == "garbage" else "[1, 2]")
    outcome.assert_refusal(core_as("agent").refused("zone.state"), "failed", "read")


def test_a_state_file_that_is_a_link_is_not_followed(zone, core_as, tmp_path):
    """Каталог состояния зоны — службы хоста; ссылку на месте файла она не проходит: «не
    прочитано», а не чужой файл за состояние зоны."""
    other = tmp_path / "elsewhere.json"
    other.write_text('{"phase": "serving", "iface": "awg0"}')
    zone.link(mk.STATE, str(other))
    outcome.assert_refusal(core_as("agent").refused("zone.state"), "failed", "read")


# ── live, plan ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cls", ["agent", "cli"])
def test_live_answers_by_type_for_the_agent_and_the_terminal(zone, core_as, cls):
    mk.units(zone, guest="active")
    got = core_as(cls).call("zone.live", nets=mk.NETS)
    assert got.guest is True, got


def test_live_says_the_guest_is_down_when_its_unit_is(zone, core_as):
    mk.units(zone, guest="inactive")
    assert core_as("agent").call("zone.live", nets=mk.NETS).guest is False


def test_plan_answers_by_type_or_refuses_but_never_invents(zone, core_as):
    """Что хост даёт зоне — тип `Plan`; не узнать — отказ `failed{output}`, а не «ничего нет»."""
    try:
        got = core_as("cli").call("zone.plan", nets=mk.NETS)
    except Exception as e:                           # noqa: BLE001
        outcome.assert_refusal(e, "failed", "output")
    else:
        outcome.check_answer("zone.plan", got)


# ── iface_show ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("iface", ["eth0", "awgpair", "awgq1a", "lo"])
def test_a_name_that_does_not_live_in_the_zone_is_invalid_before_any_program(zone, core_as, iface):
    err = core_as("agent").refused("zone.iface_show", iface=iface)
    assert err.name == "invalid", err
    outcome.check_refusal(err)
    assert zone.calls("awg") == [] and zone.calls("ip") == []


def test_a_slot_link_whose_program_fails_is_failed_without_keys(zone, core_as):
    zone.program("awg", err="Unable to access interface: No such device\n", code=1)
    mk.netns_ip(zone)
    err = core_as("agent").refused("zone.iface_show", iface=mk.SLOT_LINK)
    outcome.assert_refusal(err, "failed")
    assert mk.PEER_PSK not in repr(err.data)


# ── guest_sizes, guest_get ───────────────────────────────────────────────────
def test_sizes_of_a_guest_without_files_are_zeros(zone, core_as):
    assert core_as("agent").call("zone.guest_sizes") == GuestSizes(0, 0, 0)


def test_the_size_of_the_snapshot_is_the_place_it_takes_not_its_length(zone, core_as):
    """Разреженный снимок длиной в гигабайт места почти не занимает: потолок памяти и размер
    хранилища считаются по занятому, а не по заявленному."""
    real = zone.file(f"{mk.GUEST_DISK}/rep.bin", mk.snapshot_head(64 << 20), 0o600)
    os.truncate(real, 1 << 30)
    got = core_as("agent").call("zone.guest_sizes")
    assert 0 < got.rep < 1 << 30, got
    assert got.rep_db == 64 << 20, got


def test_a_file_that_is_not_a_snapshot_counts_for_nothing(zone, core_as):
    """Файл снимка не того формата процесс открытия не прочтёт: ни места, ни базы — как 4.2."""
    zone.file(f"{mk.GUEST_DISK}/rep.bin", b"DUMMY" * 1000, 0o600)
    assert core_as("agent").call("zone.guest_sizes") == GuestSizes(0, 0, 0)


def test_the_size_of_the_guest_base_is_the_place_it_takes(zone, core_as):
    real = zone.file(f"{mk.GUEST_STORE}/data/bot.db", b"DUMMY" * 2000, 0o600)
    os.truncate(real, 1 << 30)
    got = core_as("agent").call("zone.guest_sizes")
    assert 0 < got.db < 1 << 30 and got.rep == 0 and got.rep_db == 0, got


def test_sizes_are_never_taken_through_a_link_the_guest_put(zone, core_as):
    zone.file("/etc/victim.db", b"DUMMY" * 2000, 0o600)
    zone.dir(f"{mk.GUEST_STORE}/data")
    zone.link(f"{mk.GUEST_STORE}/data/bot.db", "/etc/victim.db")
    outcome.assert_refusal(core_as("agent").refused("zone.guest_sizes"), "failed", "read",
                           path=f"{mk.GUEST_STORE}/data/bot.db")


def test_guest_get_of_a_snapshot_over_the_ceiling_is_limit_file(zone, core_as):
    from awgbot.core.zone.model import DB_SIZE_CEIL
    real = zone.file(f"{mk.GUEST_DISK}/rep.bin", b"DUMMY", 0o600)
    os.truncate(real, DB_SIZE_CEIL + 1)
    outcome.assert_refusal(core_as("agent").refused("zone.guest_get", name="rep.bin"), "limit", "file")


def test_guest_get_of_a_sparse_snapshot_is_limit_file_without_reading_it(zone, core_as):
    """Разреженный файл в гигабайт гость делает без единого записанного байта: служба хоста его
    не копирует (ни в память, ни на диск), а отвечает пределом — сразу, не читая файл."""
    real = zone.file(f"{mk.GUEST_DISK}/rep.bin", mk.snapshot_head(64 << 20), 0o600)
    os.truncate(real, 1 << 30)
    outcome.assert_refusal(core_as("agent").refused("zone.guest_get", name="rep.bin"), "limit", "file")


def test_guest_get_of_a_written_snapshot_comes_whole(zone, core_as):
    body = mk.snapshot_head(1 << 20) + os.urandom(3 << 20)
    zone.file(f"{mk.GUEST_DISK}/rep.bin", body, 0o600)
    fd = core_as("agent").call("zone.guest_get", name="rep.bin")
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        got = b""
        while chunk := os.read(fd, 1 << 20):
            got += chunk
    finally:
        os.close(fd)
    assert got == body


def test_guest_get_of_a_missing_file_is_invalid_unknown(zone, core_as):
    outcome.assert_refusal(core_as("agent").refused("zone.guest_get", name="webhook.json"), "invalid", "unknown")


def test_guest_get_hands_the_file_by_descriptor(zone, core_as):
    zone.file(f"{mk.GUEST_STORE}/webhook.json", b'{"DUMMY": 1}\n', 0o600)
    fd = core_as("agent").call("zone.guest_get", name="webhook.json")
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        assert os.read(fd, 100) == b'{"DUMMY": 1}\n'
    finally:
        os.close(fd)


def test_guest_get_does_not_follow_a_link_the_guest_put(zone, core_as):
    zone.file("/etc/shadow", b"DUMMY root secret\n", 0o600)
    zone.link(f"{mk.GUEST_STORE}/webhook.json", "/etc/shadow")
    outcome.assert_refusal(core_as("agent").refused("zone.guest_get", name="webhook.json"), "failed", "read")


# ── guest_put ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, mode", [("tg_pool.json", 0o644), ("tg_take", 0o600), ("rep.bin", None)])
def test_a_guest_file_lands_whole_with_its_mode(zone, core_as, name, mode):
    mk.guest_user(zone)
    body = b"DUMMY " + name.encode() + b"\n"
    fd = contract.scratch_fd(body)
    try:
        assert core_as("agent").call("zone.guest_put", name=name, data=fd) is None
    finally:
        os.close(fd)
    [path] = mk.files_with(zone, body)
    if mode is not None:
        assert zone.mode(path) == mode, oct(zone.mode(path))
    if name == "rep.bin":
        assert path.startswith(mk.GUEST_DISK + "/"), path
    else:
        assert path.startswith(mk.GUEST_STORE + "/"), path


def test_a_link_in_place_of_a_guest_file_is_replaced_never_followed(zone, core_as):
    """Ссылку, которую гость положил на место файла, закладка заменяет файлом, а не проходит."""
    mk.guest_user(zone)
    zone.file("/etc/victim", b"DUMMY\n", 0o644)
    zone.link(f"{mk.GUEST_STORE}/tg_pool.json", "/etc/victim")
    fd = contract.scratch_fd(b"DUMMY pool\n")
    try:
        assert core_as("agent").call("zone.guest_put", name="tg_pool.json", data=fd) is None
    finally:
        os.close(fd)
    assert zone.read("/etc/victim") == b"DUMMY\n", "файл гостя лёг по ссылке поверх чужого"
    assert not zone.path(f"{mk.GUEST_STORE}/tg_pool.json").is_symlink()
    assert zone.read(f"{mk.GUEST_STORE}/tg_pool.json") == b"DUMMY pool\n"


def test_a_guest_file_is_never_written_through_a_link_on_its_path(zone, core_as):
    mk.guest_user(zone)
    zone.dir("/etc/victim-dir")
    zone.remove(mk.GUEST_DISK)
    zone.link(mk.GUEST_DISK, "/etc/victim-dir")
    fd = contract.scratch_fd(b"DUMMY snapshot\n")
    try:
        err = core_as("agent").refused("zone.guest_put", name="rep.bin", data=fd)
    finally:
        os.close(fd)
    outcome.assert_refusal(err, "failed", "write", path=f"{mk.GUEST_DISK}/rep.bin")
    assert zone.tree("/etc/victim-dir") == {}, "файл гостя лёг по ссылке в чужой каталог"


def test_without_the_guest_user_nothing_is_put(zone, core_as):
    zone.file("/etc/passwd", "root:x:0:0:root:/root:/bin/bash\n")
    fd = contract.scratch_fd(b"DUMMY pool\n")
    try:
        outcome.assert_refusal(core_as("agent").refused("zone.guest_put", name="tg_pool.json", data=fd), "failed",
                               "user")
    finally:
        os.close(fd)
    assert mk.files_with(zone, b"DUMMY pool\n") == []


def test_a_guest_file_over_its_limit_is_limit_file(zone, core_as):
    import tempfile
    mk.guest_user(zone)
    f = tempfile.TemporaryFile()
    os.ftruncate(f.fileno(), 1 << 30)
    fd = os.dup(f.fileno())
    f.close()
    try:
        err = core_as("agent").refused("zone.guest_put", name="tg_pool.json", data=fd)
    finally:
        os.close(fd)
    outcome.assert_refusal(err, "limit", "file")


# ── link_put, link_del ───────────────────────────────────────────────────────
def test_link_put_lays_the_side_privately_and_twice_is_false(zone, core_as):
    agent = core_as("agent")
    assert agent.call("zone.link_put", iface=mk.SLOT_LINK, conf=mk.slot_conf()) is True
    [path] = mk.files_with(zone, mk.LINK_PRIV)
    assert zone.mode(path) == 0o600, oct(zone.mode(path))
    assert agent.call("zone.link_put", iface=mk.SLOT_LINK, conf=mk.slot_conf()) is False, "тот же конфиг — не правка"
    mk.no_secret_in_args(zone)


@pytest.mark.parametrize("iface", ["awg0", "awgpair", "eth0"])
def test_a_side_of_another_form_is_invalid(zone, core_as, iface):
    err = core_as("agent").refused("zone.link_put", iface=iface, conf=mk.slot_conf())
    assert err.name == "invalid", err
    assert mk.files_with(zone, mk.LINK_PRIV) == []


def test_link_del_takes_the_config_away_too(zone, core_as):
    agent = core_as("agent")
    agent.call("zone.link_put", iface=mk.SLOT_LINK, conf=mk.slot_conf())
    zone.program("ip", err=f"Device \"{mk.SLOT_LINK}\" does not exist.\n", code=1)
    assert agent.call("zone.link_del", iface=mk.SLOT_LINK) is True
    assert mk.files_with(zone, mk.LINK_PRIV) == [], "конфиг стороны линка остался в зоне"


def test_link_del_of_nothing_is_false_not_a_refusal(zone, core_as):
    zone.program("ip", err="Device \"awglink2\" does not exist.\n", code=1)
    assert core_as("agent").call("zone.link_del", iface="awglink2") is False


def test_link_del_of_a_name_of_another_form_is_invalid(zone, core_as):
    assert core_as("agent").refused("zone.link_del", iface="awg0").name == "invalid"
