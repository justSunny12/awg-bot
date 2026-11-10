"""Обёртка скрипта зоны резерва (infra/rsvzone.py): запуск режимов, разбор
состояния, приватная запись хранилища гостя, ход процесса открытия.

Цена ошибки: секрет в аргументах скрипта виден всем в `ps` на резерве (а
резерв — чужой сервер); файл хранилища, созданный с правами по умолчанию на
долю секунды, читаем чужим процессом; ненулевой код скрипта, принятый за
успех, — бот считает зону поднятой, а клона нет; битый state.json,
уронивший разбор, — файервол хоста не рисуется вовсе.
"""
from __future__ import annotations

import os
import stat

import pytest

from awgbot.core.os.host import Done
from awgbot.infra import rsvzone
from awgbot.proto.errors import ApiError
from tests.corekit import SCRIPTS

pytestmark = pytest.mark.unit


@pytest.fixture()
def zone(tmp_path, monkeypatch):
    monkeypatch.setattr(rsvzone, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(rsvzone, "STATE_PATH", tmp_path / "state" / "state.json")
    monkeypatch.setattr(rsvzone, "OPEN_STATUS", tmp_path / "state" / "open.status")
    # путь по умолчанию у state() связан при импорте модуля — подменяем саму функцию
    orig = rsvzone.state
    monkeypatch.setattr(rsvzone, "state", lambda path=tmp_path / "state" / "state.json": orig(path))
    return tmp_path


# ── приватная запись ─────────────────────────────────────────────────────────

def test_a_private_file_is_0600_even_under_a_permissive_umask(tmp_path):
    old = os.umask(0o000)
    try:
        rsvzone.write_private(tmp_path / "d" / "secret", "DUMMY-key")
    finally:
        os.umask(old)
    path = tmp_path / "d" / "secret"
    assert path.read_text() == "DUMMY-key" and stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_a_private_write_replaces_the_old_file_whole_and_leaves_no_temporary(tmp_path):
    path = tmp_path / "rep.bin"
    rsvzone.write_private(path, b"old-old-old-old")
    rsvzone.write_private(path, b"new")
    assert path.read_bytes() == b"new", "хвост старого содержимого"
    assert os.listdir(tmp_path) == ["rep.bin"]


def test_a_failed_private_write_keeps_the_old_file_and_removes_the_temporary(tmp_path):
    path = tmp_path / "rep.bin"
    rsvzone.write_private(path, b"old")
    with pytest.raises(TypeError):
        rsvzone.write_private(path, 12345)               # не bytes и не str — запись падает посреди
    assert path.read_bytes() == b"old" and os.listdir(tmp_path) == ["rep.bin"]


# ── состояние зоны ───────────────────────────────────────────────────────────

def test_no_state_file_means_an_idle_zone(zone):
    assert rsvzone.state() == {} and rsvzone.phase() == "idle"


@pytest.mark.parametrize("text, want", [("not json", "idle"), ("[1, 2]", "idle"), ('{"phase": "dancing"}', "idle"),
                                        ('{"phase": "serving"}', "serving"), ('{"phase": "relay"}', "relay"),
                                        ('{"phase": "taking"}', "taking")])
def test_the_phase_comes_from_the_state_file_and_garbage_reads_as_idle(zone, text, want):
    (zone / "state").mkdir()
    (zone / "state" / "state.json").write_text(text)
    assert rsvzone.phase() == want


def test_the_zone_address_is_the_second_host_of_the_veth_subnet(zone):
    assert rsvzone.zone_addr() == "169.254.77.2"
    assert rsvzone.zone_addr("169.254.99.0/30") == "169.254.99.2"
    (zone / "state").mkdir()
    (zone / "state" / "state.json").write_text('{"zone_cidr": "169.254.55.4/30"}')
    assert rsvzone.zone_addr() == "169.254.55.6"
    assert rsvzone.zone_addr("не сеть") == "" and rsvzone.zone_addr("169.254.1.1/32") == ""


def test_the_open_status_roundtrips_without_secrets_and_survives_an_unwritable_directory(zone, monkeypatch):
    assert rsvzone.open_status() == {}
    rsvzone.open_status_write("clone_up", iface="awg0", port=45877)
    st = rsvzone.open_status()
    assert st["step"] == "clone_up" and st["iface"] == "awg0" and st["port"] == "45877" and st["at"]
    assert os.listdir(zone / "state") == ["open.status"]
    # каталог статуса не создать (на его месте файл): запись пишет в OPEN_STATUS — его и ломаем
    monkeypatch.setattr(rsvzone, "STATE_DIR", zone / "state" / "open.status" / "nope")
    monkeypatch.setattr(rsvzone, "OPEN_STATUS", zone / "state" / "open.status" / "nope" / "open.status")
    rsvzone.open_status_write("fail", reason="x")        # не падает
    assert rsvzone.read_json(zone / "state" / "open.status")["step"] == "clone_up", "прежний статус задет"


# ── режимы через core ────────────────────────────────────────────────────────
#
# Скрипт зоны исполняет core (`zone.*`); здесь — core прежнего процесса
# (`core_inproc`, LocalCore) над подставным хостом: скрипт — ответ хоста,
# видно окружение, ввод и срок каждого прогона.

ZONE_SCRIPT = SCRIPTS + "reserve-zone-setup.sh"
# поле `ifaces[]` проверенной части VPN — то, из чего процесс открытия собирает клон
IFACE = {"name": "awg0", "addr": "10.8.1.1/24", "port": 51820, "priv": "A" * 43 + "=",
         "obf": {"Jc": "4", "H1": "100-200"}, "peers": [{"pub": "C" * 43 + "=", "psk": "", "ip": "10.8.1.2"}]}


def zone_runs(core) -> list:
    """Прогоны скрипта зоны на подставном хосте core по порядку (`Event`)."""
    return [e for e in core.host.events if e.kind == "run" and e.argv[0] == ZONE_SCRIPT]


def zone_answer(core, answer, mode: str = "") -> None:
    """Ответ скрипта зоны (`Done`, исключение или функция) — всем режимам или одному."""
    core.host.on((ZONE_SCRIPT, f"--{mode}") if mode else (ZONE_SCRIPT,), answer)


def take(iface=None, **kw) -> str:
    """`rsvzone.take` с клоном из поля `ifaces[]` и пустыми списками по умолчанию."""
    args = {"dns": [], "upstreams": [], "admin": [], **kw}
    return rsvzone.take(rsvzone.clone_of(iface or IFACE), **args)


@pytest.fixture()
def core(core_inproc):
    zone_answer(core_inproc, Done(0, "ok\n", ""))
    return core_inproc


@pytest.mark.parametrize("mode", ["shell", "--teardown", "wipe", "relay-flush"])
def test_a_mode_by_name_runs_the_script_from_the_core_delivery_and_returns_its_text(core, mode):
    """Прежний вид вызова по имени режима (`run`) — тот же прогон у core:
    скрипт из каталога поставки core, режим — единственный аргумент."""
    zone_answer(core, Done(0, "шаг\nготово\n", ""))
    assert rsvzone.run(mode) == "шаг\nготово"
    (run,) = zone_runs(core)
    assert run.argv == (ZONE_SCRIPT, "--" + mode.lstrip("-")), run.argv


@pytest.mark.parametrize("mode", ["take", "store", "serve", "relay", "guest-mem", "plan"])
def test_a_mode_with_its_own_arguments_is_not_run_by_name(core, mode):
    """Режимы со своими параметрами зовутся своими функциями: по имени без
    них core собрал бы прогон без клона, порта или адреса."""
    with pytest.raises(rsvzone.ZoneError, match="своей функцией"):
        rsvzone.run(mode)
    assert zone_runs(core) == [] and core.calls == []


def test_a_nonzero_exit_is_a_zone_error_with_the_tail_of_the_output(core):
    zone_answer(core, Done(1, "a\nb\n", "ОШИБКА: клон не создался\nc\nd\n"))
    with pytest.raises(rsvzone.ZoneError) as e:
        rsvzone.teardown()
    assert str(e.value).splitlines() == ["b", "ОШИБКА: клон не создался", "c", "d"], str(e.value)
    zone_answer(core, Done(3, "", ""))
    with pytest.raises(rsvzone.ZoneError, match="--wipe"):
        rsvzone.wipe()


def test_warnings_of_a_successful_mode_go_to_the_journal_and_the_rest_is_debug(core, caplog):
    """Код 0, а в выводе «ВНИМАНИЕ» (NETMAP не встал, клон окна не поднялся, нет
    conntrack): вывод режима никто не пересказывает — предупреждение пишет core
    (один раз), фасад — остальное отладкой, без повтора предупреждений."""
    import logging
    zone_answer(core, Done(0, "ВНИМАНИЕ: nft не принял NETMAP подсетей клонов — …\nshell: ok\n",
                           "ВНИМАНИЕ: конфига awg1 нет — интерфейс не поднят\n"))
    caplog.set_level(logging.DEBUG)
    assert rsvzone.shell().endswith("интерфейс не поднят")
    warns = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warns == ["зона --shell: ВНИМАНИЕ: nft не принял NETMAP подсетей клонов — …",
                     "зона --shell: ВНИМАНИЕ: конфига awg1 нет — интерфейс не поднят"], warns
    debug = [r.getMessage() for r in caplog.records if r.name == "awgbot.infra.rsvzone"]
    assert debug == ["резерв: зона --shell: shell: ok"], debug


@pytest.mark.parametrize("out, err", [("", ""), ("\n  \n", "\t\n")], ids=["empty", "blank-lines"])
def test_a_silent_successful_mode_returns_empty_text_and_writes_nothing_to_the_journal(core, caplog, out, err):
    """Режим отработал молча (или одними пустыми строками): ни предупреждения,
    ни пустых отладочных строк — журнал бота не засоряется на каждом такте."""
    import logging
    zone_answer(core, Done(0, out, err))
    caplog.set_level(logging.DEBUG, logger="awgbot.infra.rsvzone")
    assert rsvzone.relay_flush() == "", "пустой вывод вернулся не пустой строкой"
    assert rsvzone.run("status") == ""
    got = [r.getMessage() for r in caplog.records if r.name == "awgbot.infra.rsvzone"]
    assert got == [], f"на пустой вывод в журнале: {got}"


def test_debug_lines_skip_blanks_and_keep_the_mode_name(core, caplog):
    """Каждая непустая строка — своей отладочной записью с именем режима
    (иначе в журнале не понять, чей это вывод); пустые между ними — не записи."""
    import logging
    zone_answer(core, Done(0, "zone=present\n\nphase=serving\n", ""))
    caplog.set_level(logging.DEBUG, logger="awgbot.infra.rsvzone")
    rsvzone.teardown()
    recs = [r for r in caplog.records if r.name == "awgbot.infra.rsvzone"]
    assert [r.getMessage() for r in recs] == ["резерв: зона --teardown: zone=present",
                                              "резерв: зона --teardown: phase=serving"], [r.getMessage() for r in recs]
    assert all(r.levelno == logging.DEBUG for r in recs), "обычная строка вывода поднята до предупреждения"


@pytest.mark.parametrize("exc, words", [
    (ApiError("unavailable", {"cmd": "reserve-zone-setup.sh"}), "служба хоста отказала (unavailable)"),
    (ApiError("failed", {"cmd": "reserve-zone-setup.sh", "why": "spawn", "os": "ENOENT"}), "служба хоста отказала (failed, spawn, ENOENT)"),
], ids=["no-script", "spawn"])
def test_a_script_that_cannot_start_is_a_zone_error_in_words(core, exc, words):
    zone_answer(core, exc)
    with pytest.raises(rsvzone.ZoneError, match=words.replace("(", r"\(").replace(")", r"\)")):
        rsvzone.wipe()


def test_a_hanging_script_is_a_zone_error_naming_the_mode_and_the_time(core):
    zone_answer(core, ApiError("failed", {"cmd": "reserve-zone-setup.sh", "why": "timeout", "tail": ""}))
    with pytest.raises(rsvzone.ZoneError, match="скрипт зоны --wipe не отработал за 110 с"):
        rsvzone.wipe()


def test_the_clone_config_goes_through_stdin_only(core):
    zone_answer(core, Done(0, "take: ok", ""), "take")
    assert take(dns=["10.8.1.1", "10.255.53.53"], upstreams=["198.51.100.53"], admin=["10.8.1.2"],
                channel_port=8789) == "take: ok"
    (run,) = zone_runs(core)
    key = IFACE["priv"]
    assert run.argv == (ZONE_SCRIPT, "--take") and key in run.stdin.decode(), run.stdin
    assert key not in " ".join(run.argv), "ключ клона в аргументах скрипта"
    assert not any(key in str(v) for v in run.env.values()), "ключ клона в окружении скрипта"
    env = run.env
    assert (env["GUEST_IF"], env["GUEST_ADDR"], env["GUEST_DNS"], env["GUEST_UPSTREAMS"], env["GUEST_ADMIN"],
            env["GUEST_CHANNEL_PORT"]) == ("awg0", "10.8.1.1/24", "10.8.1.1 10.255.53.53", "198.51.100.53", "10.8.1.2",
                                           "8789")


def test_without_a_channel_port_the_script_default_stays(core, monkeypatch):
    monkeypatch.setenv("GUEST_CHANNEL_PORT", "9999")          # окружение процесса до скрипта не доходит
    take()
    assert "GUEST_CHANNEL_PORT" not in zone_runs(core)[0].env


@pytest.mark.parametrize("port, want", [(443, "443"), (8443, "8443"), (0, "")])
def test_serve_passes_the_webhook_port_for_the_host_firewall(core, port, want):
    rsvzone.serve(port)
    (run,) = zone_runs(core)
    assert run.argv[1] == "--serve" and run.env["WEBHOOK_PORT"] == want


def test_relay_passes_the_address_of_the_main_for_the_tail(core):
    rsvzone.relay("203.0.113.5:45877")
    (run,) = zone_runs(core)
    assert run.env["RELAY_TO"] == "203.0.113.5:45877" and run.argv[1] == "--relay"


def test_a_relay_target_out_of_shape_is_a_zone_error_without_a_run(core):
    with pytest.raises(rsvzone.ZoneError, match="invalid"):
        rsvzone.relay("203.0.113.5:45877; reboot")
    assert zone_runs(core) == []


def test_plan_and_status_parse_key_value_lines_and_report_an_error_instead_of_raising(core):
    zone_answer(core, Done(0, "store=tmpfs-noswap\ncake=yes\nwebhook_port=443\nzone=absent\n", ""))
    assert rsvzone.plan() == {"store": "tmpfs-noswap", "cake": "yes", "webhook_port": "443", "zone": "absent"}
    zone_answer(core, Done(1, "", "boom"))
    st, pl = rsvzone.status(), rsvzone.plan()
    assert list(st) == ["error"] and "boom" in st["error"], st
    assert list(pl) == ["error"] and "boom" in pl["error"], pl


def test_guest_start_and_stop_are_pairs_and_a_refusal_carries_the_reason(core):
    """Юнит гостя — у core: удача — (True, ""), отказ systemd — (False, причина
    с хвостом), а не исключение в такт резерва."""
    assert rsvzone.guest_start() == (True, "") and rsvzone.guest_stop() == (True, "")
    assert [c for c in core.host.commands() if c[0] == "systemctl"] == [
        ("systemctl", "reset-failed", rsvzone.GUEST_UNIT), ("systemctl", "start", rsvzone.GUEST_UNIT),
        ("systemctl", "stop", rsvzone.GUEST_UNIT)]
    core.host.on(("systemctl", "start"), Done(1, "", "Job for awg-bot-guest.service failed\n"))
    ok, why = rsvzone.guest_start()
    assert ok is False and "start" in why and "failed" in why, why


def test_reading_json_of_the_store_survives_garbage(tmp_path):
    p = tmp_path / "w.json"
    assert rsvzone.read_json(p) == {}
    p.write_text("{oops")
    assert rsvzone.read_json(p) == {}
    p.write_text("[1]")
    assert rsvzone.read_json(p) == {}
    p.write_text('{"port": 443}')
    assert rsvzone.read_json(p) == {"port": 443}
