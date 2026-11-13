"""core: группа `unit` (`core/unit/`) — юниты systemd из реестра core:
состояние (`systemctl show`), перезапуск, строки `Environment=` юнита и их
правка у юнита обвязки шлюза; провод и фасад агента `infra/gwguard` поверх них.

Хост — подставной (`FakeHost`): юнит — файл в его памяти, `systemctl show /
restart / daemon-reload` — его ответы; отказ «программы нет» и срок —
те же `ApiError`, что даёт настоящий хост (`unavailable`; `failed` с
`why: timeout`).

Цена ошибки:
- в строку юнита пролезло значение не по форме (`;`, кавычка, перевод
  строки) — systemd исполнит дописанное `ExecStart=` от root на каждом
  перезапуске обвязки;
- правка задела чужую строку или встала после `ExecStart=` — скрипт обвязки не
  узнаёт своё устройство или не видит новой настройки;
- тот же текст переписан и перечитан — лишний `daemon-reload` на каждой
  доставке; не перечитался, а новый текст остался — следующая доставка видит
  «совпало», и обвязка живёт со старыми значениями до перезагрузки;
- прежние строки в ответе не те — откат неудачной транзакции оставляет новые
  ключи признания при прежнем аплинке, и линк опускается как у чужого;
- перезапуск, не уложившийся в срок, назван простым отказом — транзакция
  откатывает файлы и перезапускает юнит поверх ещё работающего прогона;
- гостевой экземпляр дошёл до core — правит юнит обвязки самого хоста.
"""
from __future__ import annotations

import pytest

from awgbot.common import config, timeouts
from awgbot.core.os.host import Done
from awgbot.core.unit import api as unit_api
from awgbot.core.unit import ops as U
from awgbot.core.unit.model import UNIT_LINES, UnitEnvLine, UnitEnvPut, UnitState
from awgbot.core.unit.ops import Units
from awgbot.infra import coreclient, gwguard
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, File, core_over
from tests.unit._gw_unit_common import UNIT_TEXT

pytestmark = pytest.mark.unit

GW = U.GW_UNIT
PATH = f"{U.UNIT_DIR}/{GW}"
SHOW = ("systemctl", "show", GW)
RESTART = ("systemctl", "restart", GW)
RELOAD = ("systemctl", "daemon-reload")
KEY_A = "A" * 43 + "="                          # ключ признания по форме (base64 32 байт)
KEY_B = "b+/" + "9" * 40 + "="
HOST_TIMEOUT = ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""})   # как у LinuxHost
QUOTED = UNIT_TEXT.replace("Environment=GATEWAY_PUBKEY=AAAAPUBKEY=", f'Environment="GATEWAY_PUBKEY={KEY_A}"')


def _units(text: str | None = UNIT_TEXT, mode: int = 0o600):
    host = FakeHost()
    if text is not None:
        host.files[PATH] = File(text.encode("utf-8"), mode)
    return host, Units(host)


def _text(host) -> str:
    return host.files[PATH].data.decode("utf-8")


def _writes(host):
    return [e for e in host.events if e.kind == "write" and e.path == PATH]


def _env(lines):
    return {ln.key: ln.value for ln in lines}


# ── state ────────────────────────────────────────────────────────────────────

def test_state_reads_the_three_properties_of_the_unit():
    host, units = _units()
    host.on(SHOW, Done(0, "ActiveState=activating\nUnitFileState=enabled\nResult=exit-code\nmusor\n", ""))
    assert units.state(GW) == UnitState("activating", "enabled", "exit-code")
    run = [e for e in host.events if e.kind == "run"]
    assert run[0].argv == ("systemctl", "show", GW, "--property=ActiveState", "--property=UnitFileState",
                           "--property=Result"), run[0].argv
    assert run[0].timeout < timeouts.LOCAL_READ, "чтение состояния не укладывается в класс чтения"


@pytest.mark.parametrize("answer", [ApiError("unavailable", {"cmd": "systemctl"}), HOST_TIMEOUT,
                                    Done(1, "", "Failed to connect to bus")],
                         ids=["no-systemctl", "hang", "bus"])
def test_state_without_an_answer_from_systemd_is_empty_not_an_error(answer):
    """systemd не ответил — пустое состояние, а не отказ: снимок шлюза и
    проверка «юнит стартует» обязаны пережить сломанную шину и сказать
    «неизвестно», а не уронить такт."""
    host, units = _units()
    host.on(SHOW, answer)
    assert units.state(GW) == UnitState("", "", "")


# ── реестр ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["ssh.service", "awg-link-gw", "../awg-link-gw.service", ""])
@pytest.mark.parametrize("op", ["state", "restart", "env", "env_put"])
def test_a_unit_outside_the_registry_is_refused_by_every_operation(op, name):
    """Юнит не из реестра — `invalid {name, unknown}` до хоста: агент не
    перезапускает и не читает чужие службы (sshd, сам core) через core."""
    host, units = _units()
    args = (name, (UnitEnvLine("LAN_MODE", "1"),)) if op == "env_put" else (name,)
    with pytest.raises(ApiError) as ei:
        getattr(units, op)(*args)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "name", "why": "unknown"}), ei.value
    assert host.events == [], f"{op} чужого юнита дошёл до хоста"


def test_every_registered_unit_can_be_asked_and_restarted():
    host, units = _units()
    ours = sorted(U.UNITS - U.STATE_ONLY)
    for name in sorted(U.UNITS):
        units.state(name)
    for name in ours:
        units.restart(name)
    assert sorted(a[2] for a in host.commands() if a[1] == "show") == sorted(U.UNITS)
    restarts = [a for a in host.commands() if "restart" in a]
    assert sorted(a[-1] for a in restarts) == ours
    assert [a for a in restarts if a[1] != "restart"] == [("systemctl", "--no-block", "restart", "awg-bot.service")]


def test_the_agents_own_service_is_restarted_without_waiting():
    """Перезапуска своей службы просит сам агент: приказ ставится в очередь
    systemd (`--no-block`) — ответ уходит раньше, чем агента остановят, и
    срок короткий (работы systemd не ждём). Отказ systemd — отказ с хвостом."""
    assert U.NO_WAIT == {"awg-bot.service"} and U.NO_WAIT <= U.UNITS - U.STATE_ONLY
    host, units = _units()
    assert units.restart("awg-bot.service") is None
    (run,) = [e for e in host.events if e.kind == "run"]
    assert run.argv == ("systemctl", "--no-block", "restart", "awg-bot.service") and run.timeout == U.QUEUE_S
    assert U.QUEUE_S < timeouts.LOCAL_SCRIPT
    host.on(("systemctl", "--no-block", "restart"), Done(1, "", "Failed to restart awg-bot.service: Unit not found.\n"))
    with pytest.raises(ApiError) as ei:
        units.restart("awg-bot.service")
    assert ei.value.name == "failed" and ei.value.data["why"] == "restart" and "not found" in ei.value.data["tail"]
    with pytest.raises(ApiError) as ei:
        units.env_put("awg-bot.service", (UnitEnvLine("ADMIN_IPS", "10.8.1.2"),))
    assert ei.value.name == "invalid", "строки окружения правятся только у юнита обвязки шлюза"


def test_a_foreign_service_is_only_asked_never_restarted_or_edited():
    """firewalld — второй владелец правил файервола: core отвечает, жив ли он,
    и только. Перезапуск поставил бы его правила поверх принятой таблицы, а
    правка строк — чужой юнит."""
    host, units = _units()
    assert U.STATE_ONLY == {"firewalld.service"} and U.STATE_ONLY <= U.UNITS
    host.on(("systemctl", "show", "firewalld.service"), Done(0, "ActiveState=active\nUnitFileState=enabled\nResult=success\n", ""))
    assert units.state("firewalld.service") == UnitState("active", "enabled", "success")
    n = len(host.events)
    for call in (lambda: units.restart("firewalld.service"),
                 lambda: units.env_put("firewalld.service", (UnitEnvLine("ADMIN_IPS", "10.8.1.2"),))):
        with pytest.raises(ApiError) as ei:
            call()
        assert (ei.value.name, ei.value.data) == ("invalid", {"path": "name", "why": "readonly"}), ei.value
    assert host.events[n:] == [], "чужой юнит тронут"


def test_the_state_of_a_foreign_service_goes_by_the_wire_and_its_restart_does_not():
    host = FakeHost()
    core = core_over(host)
    ip = InProc(core.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    stub = remote(unit_api.Api, "unit", ip)
    host.on(("systemctl", "show", "firewalld.service"), Done(0, "ActiveState=inactive\nUnitFileState=disabled\nResult=success\n", ""))
    assert stub.state("firewalld.service") == UnitState("inactive", "disabled", "success")
    host.on(("systemctl", "show", "firewalld.service"), ApiError("unavailable", {"cmd": "systemctl"}))
    assert stub.state("firewalld.service") == UnitState("", "", ""), "systemd не ответил — пусто, а не «не жив»"
    with pytest.raises(RemoteError) as ei:
        stub.restart("firewalld.service")
    assert ei.value.name == "invalid" and ei.value.data.get("why") == "readonly", ei.value
    assert not [c for c in host.commands() if c[1] == "restart"]


# ── restart ──────────────────────────────────────────────────────────────────

def test_restart_runs_systemctl_with_its_ceiling():
    host, units = _units()
    assert units.restart(GW) is None
    run = [e for e in host.events if e.kind == "run"]
    assert [e.argv for e in run] == [RESTART] and run[0].timeout == 90, run
    assert run[0].timeout * 1000 < timeouts.CLASS_MS["script"], "срок рестарта не меньше класса операции"


def test_a_refused_restart_carries_the_tail_of_systemd():
    """Отказ — `failed` с хвостом: человек в чате видит причину («Job failed»),
    а не «не перевыставилась»."""
    host, units = _units()
    host.on(RESTART, Done(1, "", "x" * 400 + "Job for awg-link-gw.service failed"))
    with pytest.raises(ApiError) as ei:
        units.restart(GW)
    assert ei.value.name == "failed" and ei.value.data["why"] == "restart", ei.value
    assert ei.value.data["cmd"] == "systemctl" and ei.value.data["tail"].endswith("failed"), ei.value.data


def test_a_restart_over_its_ceiling_is_told_apart_from_a_refusal():
    """Прогон дольше срока — отказ, по которому видно «срок вышел», а не
    «отказал»: вызывающий не должен откатывать поверх работающего прогона."""
    host, units = _units()
    host.on(RESTART, HOST_TIMEOUT)
    with pytest.raises(ApiError) as ei:
        units.restart(GW)
    assert ei.value.name == "timeout" or ei.value.data.get("why") == "timeout", ei.value


# ── env ──────────────────────────────────────────────────────────────────────

def test_env_reads_lines_with_and_without_quotes():
    """Генератор пишет часть строк без кавычек, канал — в кавычках: оба вида
    — одно значение; строка не `Environment=` (EnvironmentFile, комментарий)
    — не строка окружения."""
    _host, units = _units()
    got = _env(units.env(GW))
    assert got["CLIENT_SUBNET"] == "10.8.1.0/24" and got["ADMIN_IPS"] == "10.8.1.2", got
    assert got["GATEWAY_PREV_PUBKEY"] == "" and got["PEER_LAN_NETS"] == "", got
    assert "EnvironmentFile" not in str(got) and len(got) == 10, got


def test_env_of_an_absent_unit_is_empty():
    """Обвязку откатили (`--rollback`) — юнита нет: строк нет, а не отказ."""
    _host, units = _units(None)
    assert units.env(GW) == ()


# ── env_put: правка ──────────────────────────────────────────────────────────

def test_a_line_is_replaced_in_place_and_nothing_else_moves():
    host, units = _units()
    res = units.env_put(GW, (UnitEnvLine("LAN_SUBNETS", "192.168.70.0/24 10.20.0.0/16"),))
    assert res == UnitEnvPut(True, (UnitEnvLine("LAN_SUBNETS", "192.168.68.0/24"),)), res
    want = UNIT_TEXT.replace('"LAN_SUBNETS=192.168.68.0/24"', '"LAN_SUBNETS=192.168.70.0/24 10.20.0.0/16"')
    assert _text(host) == want, "задеты чужие строки или сдвинут порядок"


def test_a_new_key_goes_before_the_environment_file_line():
    """Ключа не было (обвязка старого образца) — строка встаёт перед первым
    `EnvironmentFile=`, туда, где её ставит генератор: после `ExecStart=`
    скрипт её бы не увидел."""
    host, units = _units(UNIT_TEXT.replace('Environment="PEER_LAN_NETS="\n', ""))
    res = units.env_put(GW, (UnitEnvLine("PEER_LAN_NETS", "10.30.0.0/24"),))
    text = _text(host)
    assert text.index('Environment="PEER_LAN_NETS=10.30.0.0/24"\nEnvironmentFile=') > 0, text
    assert res.prev == (UnitEnvLine("PEER_LAN_NETS", "", False),), "«не было» не отличено от «было пусто»"


def test_without_an_environment_file_the_new_key_goes_before_exec_start():
    base = UNIT_TEXT.replace("EnvironmentFile=-/etc/awg-gw/firewall.env\n", "")
    host, units = _units(base)
    units.env_put(GW, (UnitEnvLine("AWG_GW_UNIT_RUN", "1"),))
    assert 'Environment="AWG_GW_UNIT_RUN=1"\nExecStart=' in _text(host), _text(host)


def test_present_false_removes_the_line():
    host, units = _units()
    res = units.env_put(GW, (UnitEnvLine("RESOLVER", "", False),))
    assert "RESOLVER" not in _text(host) and res.changed
    assert _text(host) == UNIT_TEXT.replace("Environment=RESOLVER=10.9.1.1\n", ""), "снята не одна строка"
    assert res.prev == (UnitEnvLine("RESOLVER", "10.9.1.1"),), res.prev


def test_removing_a_line_that_is_not_there_changes_nothing():
    host, units = _units()
    res = units.env_put(GW, (UnitEnvLine("NOPE_KEY", "", False),))
    assert res == UnitEnvPut(False, (UnitEnvLine("NOPE_KEY", "", False),)), res
    assert host.events == [], "без изменений — без записи и без reload"


def test_the_same_text_is_neither_written_nor_reloaded():
    """Повтор доставки (те же строки, в том виде, как стоят) — ни записи, ни
    `daemon-reload`: иначе каждый снимок перечитывал бы все юниты хоста."""
    host, units = _units()
    res = units.env_put(GW, (UnitEnvLine("ADMIN_IPS", "10.8.1.2"), UnitEnvLine("LAN_SUBNETS", "192.168.68.0/24")))
    assert res == UnitEnvPut(False, (UnitEnvLine("ADMIN_IPS", "10.8.1.2"),
                                     UnitEnvLine("LAN_SUBNETS", "192.168.68.0/24"))), res
    assert host.events == [], host.events


def test_a_change_is_written_private_and_then_reloaded():
    """Юнит прежнего выпуска лежал 0644 (с конфигом аплинка внутри) — правка
    оставляет 0600; сначала запись, потом `daemon-reload`: обратный порядок
    перечитал бы прежний текст."""
    host, units = _units(mode=0o644)
    units.env_put(GW, (UnitEnvLine("ADMIN_IPS", "10.8.1.2 10.8.1.7"),))
    assert host.kinds() == ["write", "run"] and host.commands() == [RELOAD], host.events
    assert host.files[PATH].mode == 0o600, oct(host.files[PATH].mode)


def test_the_answer_names_previous_lines_for_every_named_key():
    host, units = _units(UNIT_TEXT.replace("Environment=GATEWAY_PREV_PUBKEY=\n", ""))
    res = units.env_put(GW, (UnitEnvLine("GATEWAY_PUBKEY", KEY_A), UnitEnvLine("GATEWAY_PREV_PUBKEY", KEY_B)))
    assert res.prev == (UnitEnvLine("GATEWAY_PUBKEY", "AAAAPUBKEY="), UnitEnvLine("GATEWAY_PREV_PUBKEY", "", False)), \
        res.prev
    assert _env(units.env(GW))["GATEWAY_PUBKEY"] == KEY_A and _env(units.env(GW))["GATEWAY_PREV_PUBKEY"] == KEY_B


def test_rolling_back_with_prev_restores_a_channel_written_unit_byte_for_byte():
    """Откат — та же правка прежними строками: строки, которые уже писал канал
    (в кавычках), и строка, которой не было, возвращаются байт в байт."""
    base = QUOTED.replace('Environment="PEER_LAN_NETS="\n', "")
    host, units = _units(base)
    res = units.env_put(GW, (UnitEnvLine("GATEWAY_PUBKEY", KEY_B), UnitEnvLine("PEER_LAN_NETS", "10.30.0.0/24"),
                             UnitEnvLine("ADMIN_IPS", "10.8.1.9")))
    assert _text(host) != base
    back = units.env_put(GW, res.prev)
    assert _text(host) == base, "откат прежними строками не вернул юнит"
    assert back.changed and host.commands() == [RELOAD, RELOAD]


def test_rolling_back_with_prev_restores_a_generator_written_unit_byte_for_byte():
    """Генератор обвязки пишет `GATEWAY_PUBKEY`, `LAN_MODE`, `RESOLVER` без
    кавычек. Откат прежними строками обязан вернуть его текст байт в байт, как
    прежний откат текстом: иначе после каждой сорванной транзакции юнит
    расходится с тем, что пишет генератор, а «тот же текст» перестаёт
    совпадать."""
    base = UNIT_TEXT.replace("GATEWAY_PUBKEY=AAAAPUBKEY=", f"GATEWAY_PUBKEY={KEY_A}")   # как пишет генератор
    host, units = _units(base)
    res = units.env_put(GW, (UnitEnvLine("GATEWAY_PUBKEY", KEY_B), UnitEnvLine("RESOLVER", "10.9.1.2")))
    units.env_put(GW, res.prev)
    assert _text(host) == base, "откат прежними строками оставил строки генератора в другом виде"


# ── env_put: форма ───────────────────────────────────────────────────────────

BAD_VALUES = [
    ("LAN_SUBNETS", "192.168.1.0/24;reboot"),
    ("LAN_SUBNETS", '192.168.1.0/24"'),
    ("LAN_SUBNETS", "192.168.1.0/24\nExecStart=/bin/sh"),
    ("ADMIN_IPS", "$(id)"),
    ("RESOLVER", "a"),
    ("GATEWAY_PUBKEY", "AAAAPUBKEY="),                       # не 32 байта
    ("GATEWAY_PUBKEY", "A" * 44),                            # без `=` на конце
    ("GATEWAY_PREV_PUBKEY", KEY_A + "\nExecStart=/bin/sh"),
    ("GATEWAY_PUBKEY", "A" * 42 + "!="),
]


@pytest.mark.parametrize("key,value", BAD_VALUES)
def test_a_value_out_of_shape_is_refused_before_the_file(key, value):
    host, units = _units()
    with pytest.raises(ApiError) as ei:
        units.env_put(GW, (UnitEnvLine("ADMIN_IPS", "10.8.1.7"), UnitEnvLine(key, value)))
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": f"lines.{key}", "why": "shape"}), ei.value
    assert host.events == [] and _text(host) == UNIT_TEXT, "часть правки записана до отказа"


@pytest.mark.parametrize("key", ["lan_mode", "1KEY", "", "LAN-MODE", "A" * 49])
def test_a_key_out_of_shape_is_refused(key):
    host, units = _units()
    with pytest.raises(ApiError) as ei:
        units.env_put(GW, (UnitEnvLine(key, "1"),))
    assert ei.value.name == "invalid" and ei.value.data["why"] == "shape", ei.value
    assert host.events == []


@pytest.mark.parametrize("key", ["GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY"])
def test_an_empty_recognition_key_is_a_valid_value(key):
    """Ключа признания может не быть (прежнего — почти всегда): пустое
    значение допустимо."""
    host, units = _units()
    units.env_put(GW, (UnitEnvLine(key, ""),))
    assert _env(units.env(GW))[key] == ""


def test_lines_of_a_foreign_unit_are_read_only():
    host, units = _units()
    host.files[f"{U.UNIT_DIR}/dnsmasq.service"] = File(b"[Service]\nExecStart=/usr/sbin/dnsmasq\n", 0o644)
    with pytest.raises(ApiError) as ei:
        units.env_put("dnsmasq.service", (UnitEnvLine("LAN_MODE", "1"),))
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "name", "why": "readonly"}), ei.value
    assert host.events == []


def test_a_unit_without_a_start_line_is_left_alone():
    broken = "[Service]\nEnvironment=LAN_MODE=1\n"
    host, units = _units(broken)
    with pytest.raises(ApiError) as ei:
        units.env_put(GW, (UnitEnvLine("LAN_SUBNETS", "192.168.70.0/24"),))
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "unit", "why": "no_exec"}), ei.value
    assert host.events == [] and _text(host) == broken


def test_an_absent_unit_is_not_created_by_a_rewrite():
    host, units = _units(None)
    with pytest.raises(ApiError) as ei:
        units.env_put(GW, (UnitEnvLine("LAN_MODE", "1"),))
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "unit", "why": "absent"}), ei.value
    assert host.events == [] and PATH not in host.files


# ── env_put: отказ daemon-reload ─────────────────────────────────────────────

@pytest.mark.parametrize("answer", [Done(1, "", "Access denied"), ApiError("unavailable", {"cmd": "systemctl"}),
                                    HOST_TIMEOUT], ids=["refused", "no-systemctl", "hang"])
def test_a_failed_reload_puts_the_previous_text_back(answer):
    """systemd не перечитал — прежний текст на диске байт в байт и отказ:
    новые значения в файле при старых в systemd — «совпало» на следующей
    доставке и ни одного перезапуска."""
    host, units = _units(mode=0o644)
    host.on(RELOAD, answer)
    with pytest.raises(ApiError) as ei:
        units.env_put(GW, (UnitEnvLine("ADMIN_IPS", "10.8.1.2 10.8.1.7"),))
    assert _text(host) == UNIT_TEXT, "после отказа reload остался новый текст"
    assert [w.data for w in _writes(host)][-1] == UNIT_TEXT.encode() and len(_writes(host)) == 2
    if isinstance(answer, Done):
        assert ei.value.name == "failed" and ei.value.data["why"] == "reload", ei.value
        assert ei.value.data["tail"] == "Access denied", ei.value.data


# ── провод ───────────────────────────────────────────────────────────────────

def _stub(tmp_path, host):
    built = core_over(host, str(tmp_path / "desired"))
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return remote(unit_api.Api, "unit", ip), ip


def test_operation_kinds_and_time_classes():
    """Перезапуск обвязки — прогон скрипта (класс `script`, до двух минут):
    в классе действия (минута) ответ не дождался бы конца прогона."""
    ops = ops_of(unit_api.Api, "unit")
    assert {n: kind_of(f) for n, f in ops.items()} == {"state": "read", "env": "read", "restart": "act",
                                                        "env_put": "act", "adapter_put": "act",
                                                        "adapter_settle": "act", "adapter_off": "act"}
    assert time_ms(ops["restart"]) == timeouts.CLASS_MS["script"]
    assert time_ms(ops["state"]) == time_ms(ops["env"]) == timeouts.CLASS_MS["read"]


def test_state_env_and_put_over_the_wire(tmp_path):
    host, _ = _units()
    host.on(SHOW, Done(0, "ActiveState=active\nUnitFileState=enabled\nResult=success\n", ""))
    api, _ip = _stub(tmp_path, host)
    assert api.state(GW) == UnitState("active", "enabled", "success")
    assert _env(api.env(GW))["LAN_MODE"] == "1"
    res = api.env_put(GW, (UnitEnvLine("LAN_MODE", "0"),))
    assert res == UnitEnvPut(True, (UnitEnvLine("LAN_MODE", "1"),)), res
    assert "Environment=LAN_MODE=0\n" in _text(host)                 # строка генератора без кавычек — вид сохранён
    api.restart(GW)
    assert host.commands()[-1] == RESTART


def test_more_lines_than_the_contract_allows_are_refused_before_the_host(tmp_path):
    """17 строк одной правкой — сверх договора: заглушка не отправляет, а core,
    получив в обход заглушки, отвечает `invalid` до модуля. Юнит не тронут."""
    host, _ = _units()
    api, ip = _stub(tmp_path, host)
    lines = tuple(UnitEnvLine(f"K{i}", "1") for i in range(UNIT_LINES + 1))
    with pytest.raises(ValueError, match="above_max"):
        api.env_put(GW, lines)
    wire = {"name": GW, "lines": [{"key": ln.key, "value": ln.value, "present": True} for ln in lines]}
    with pytest.raises(RemoteError) as ei:
        ip.call("unit.env_put", wire)
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "above_max"), ei.value
    assert host.events == [] and _text(host) == UNIT_TEXT


def test_exactly_the_contract_limit_is_taken(tmp_path):
    host, _ = _units()
    api, _ip = _stub(tmp_path, host)
    lines = tuple(UnitEnvLine(f"K{i}", "1") for i in range(UNIT_LINES))
    assert api.env_put(GW, lines).changed
    assert all(f'Environment="K{i}=1"' in _text(host) for i in range(UNIT_LINES))


def test_a_restart_refusal_reaches_the_caller_with_its_tail(tmp_path):
    host, _ = _units()
    host.on(RESTART, Done(1, "", "Job failed"))
    api, _ip = _stub(tmp_path, host)
    with pytest.raises(RemoteError) as ei:
        api.restart(GW)
    assert (ei.value.name, ei.value.data.get("why"), ei.value.data.get("tail")) == ("failed", "restart", "Job failed")


# ── фасад агента: infra/gwguard ──────────────────────────────────────────────

@pytest.fixture()
def gw(core_inproc):
    core_inproc.host.files[PATH] = File(UNIT_TEXT.encode(), 0o600)
    return core_inproc


def test_unit_set_env_returns_the_previous_lines_and_restore_takes_them(gw):
    prev = gwguard.unit_set_env({"ADMIN_IPS": "10.8.1.2 10.8.1.7", "AWG_GW_UNIT_RUN": "1"})
    assert prev == {"ADMIN_IPS": "10.8.1.2", "AWG_GW_UNIT_RUN": None}, prev
    assert gwguard.unit_env("ADMIN_IPS") == "10.8.1.2 10.8.1.7" and gwguard.unit_env("AWG_GW_UNIT_RUN") == "1"
    gwguard.unit_restore(prev)
    assert gw.host.files[PATH].data == UNIT_TEXT.encode(), "откат фасада не вернул юнит"
    assert "unit.env_put" in gw.calls


def test_unit_set_env_refuses_a_bad_value_in_words_without_asking_core(gw):
    with pytest.raises(gwguard.GwGuardError, match="LAN_SUBNETS: недопустимые символы"):
        gwguard.unit_set_env({"LAN_SUBNETS": "1;reboot"})
    assert gw.calls == [], "значение не по форме ушло в core"


def test_restoring_from_the_previous_release_text_is_refused(gw):
    """Журнал транзакции прежнего выпуска нёс текст юнита целиком. Такой откат
    core не делает: отказ словами, юнит не тронут (иначе текст прежнего
    выпуска лёг бы поверх юнита нового генератора)."""
    with pytest.raises(gwguard.GwGuardError, match="прежним текстом"):
        gwguard.unit_restore(UNIT_TEXT)
    assert gw.calls == [] and gw.host.files[PATH].data == UNIT_TEXT.encode()


def test_restoring_nothing_does_not_ask_core(gw):
    gwguard.unit_restore({})
    assert gw.calls == []


def test_a_refusal_of_core_reaches_the_agent_as_gwguard_error(gw):
    del gw.host.files[PATH]
    with pytest.raises(gwguard.GwGuardError, match=r"служба хоста отказала \(invalid, absent\)"):
        gwguard.unit_set_env({"LAN_MODE": "1"})


def test_readers_go_through_core(gw):
    gw.host.files[PATH] = File(UNIT_TEXT.replace('"ADMIN_IPS=10.8.1.2"', '"ADMIN_IPS=10.8.1.2 10.8.1.3"').encode(),
                               0o600)
    assert gwguard.unit_env("LAN_SUBNETS") == "192.168.68.0/24"
    assert gwguard.unit_admin_ips() == ["10.8.1.2", "10.8.1.3"]
    assert gwguard.lan_mode() is True
    assert gwguard.unit_env_all()["GATEWAY_PUBKEY"] == "AAAAPUBKEY="
    assert gwguard.unit_env("NOPE") == ""
    assert set(gw.calls) == {"unit.env"}, gw.calls
    gw.host.files[PATH] = File(UNIT_TEXT.replace("LAN_MODE=1", "LAN_MODE=0").encode(), 0o600)
    assert gwguard.lan_mode() is False


def test_unit_state_keeps_the_old_shape_and_drops_empty_fields(gw):
    gw.host.on(SHOW, Done(0, "ActiveState=failed\nUnitFileState=\nResult=exit-code\n", ""))
    assert gwguard.unit_state() == {"ActiveState": "failed", "Result": "exit-code"}
    gw.host.on(SHOW, ApiError("unavailable", {"cmd": "systemctl"}))
    assert gwguard.unit_state() == {}


def test_unit_state_with_every_field_empty_is_not_known(gw):
    """systemctl промолчал (все три поля пусты) — состояние не узнано: пустой
    словарь, а не «юнит есть, автозапуск выключен». Иначе панель шлюза на 45
    минут краснела бы «автозапуск обвязки не включён» без факта."""
    gw.host.on(SHOW, Done(0, "ActiveState=\nUnitFileState=\nResult=\n", ""))
    assert gwguard.unit_state() == {}
    gw.host.on(SHOW, Done(0, "ActiveState=active\nUnitFileState=\nResult=\n", ""))
    assert gwguard.unit_state() == {"ActiveState": "active"}, "одно непустое поле — уже ответ"


def test_unit_env_known_tells_an_empty_line_from_an_unanswered_core(gw):
    """Значение строки юнита — как есть (без краевых пробелов), строки нет —
    пусто; core не ответил — None: «не узнать» — не «VPN-транзит выключен» и не
    «адресов администратора нет» (по пустому домен снимает записи SMB и
    переподнимает линк к резерву с пустым списком)."""
    gw.host.files[PATH] = File(UNIT_TEXT.replace('"ADMIN_IPS=10.8.1.2"', '"ADMIN_IPS= 10.8.1.2 10.8.1.3 "').encode(),
                               0o600)
    assert gwguard.unit_env_known("ADMIN_IPS") == "10.8.1.2 10.8.1.3"
    assert gwguard.unit_env_known("LAN_MODE") == "1"
    assert gwguard.unit_env_known("NOPE") == "", "нет строки — пусто, а не «не узнать»"
    del gw.host.files[PATH]
    assert gwguard.unit_env_known("LAN_MODE") == "", "юнита нет — строк нет (core так отвечает), это не отказ"


@pytest.mark.parametrize("refusal", [RemoteError("unavailable", {"why": "socket"}, via="core"),
                                     RemoteError("busy", {"why": "pool"}, via="core"),
                                     RemoteError("timeout", {}, via="core")], ids=["down", "busy", "timeout"])
def test_unit_env_known_of_a_core_that_did_not_answer_is_none(gw, monkeypatch, refusal):
    import types

    def env(name):
        raise refusal

    monkeypatch.setattr(coreclient, "unit", lambda: types.SimpleNamespace(env=env))
    assert gwguard.unit_env_known("LAN_MODE") is None, "отказ core прочитан как пустое значение"
    assert gwguard.unit_env("LAN_MODE") == "", "прежний читатель — прежний ответ"


def test_reassert_ok(gw):
    assert gwguard.reassert() == (True, "")
    assert gw.host.commands() == [RESTART]


def test_reassert_refusal_keeps_the_reason_and_is_not_a_timeout(gw):
    gw.host.on(RESTART, Done(1, "", "Job for awg-link-gw.service failed"))
    got = gwguard.reassert()
    ok, err = got
    assert ok is False and "Job for awg-link-gw.service failed" in err and len(err) <= 300, err
    assert not gwguard.is_timeout(got), "отказ принят за срок — транзакция не откатилась бы"


def test_reassert_without_systemctl_is_a_refusal(gw):
    gw.host.on(RESTART, ApiError("unavailable", {"cmd": "systemctl"}))
    got = gwguard.reassert()
    ok, err = got
    assert ok is False and err and not gwguard.is_timeout(got), err


@pytest.mark.parametrize("answer", [HOST_TIMEOUT, ApiError("timeout", {"op": "unit.restart"})],
                         ids=["host-ceiling", "call-ceiling"])
def test_reassert_over_its_ceiling_is_reported_as_a_timeout(gw, answer):
    """Прогон обвязки не уложился в срок: юнит ещё работает. Реассерт обязан
    вернуть итог с кодом срока (и словами `TIMEOUT_MARK`) — по коду транзакция ждёт юнит, а не
    откатывает файлы и не перезапускает его поверх. Срок рестарта у core
    (90 с) короче потолка вызова, поэтому первым срабатывает срок хоста —
    `failed` с `why: timeout`, как его даёт `LinuxHost`."""
    gw.host.on(RESTART, answer)
    got = gwguard.reassert()
    ok, err = got
    assert ok is False and gwguard.is_timeout(got), f"срок прогона не распознан: {err!r}"
    assert gwguard.TIMEOUT_MARK in err, f"слова о сроке изменились: {err!r}"
    assert "90 с" in err, f"текст называет не срок core: {err!r}"


GUEST_CALLS = [
    ("unit_text", (), ""),
    ("unit_env_all", (), {}),
    ("unit_state", (), {}),
    ("unit_env", ("LAN_MODE",), ""),
    ("unit_admin_ips", (), []),
    ("lan_mode", (), False),
    ("unit_env_known", ("LAN_MODE",), ""),
]


def test_the_guest_instance_never_reaches_core(gw, monkeypatch):
    """Гостевой экземпляр (бот второй стороны в зоне резерва) — не шлюз: юнит
    обвязки хоста он не читает и не правит, к core не ходит ни разу."""
    asked = []
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "unit", lambda: asked.append("unit") or (_ for _ in ()).throw(AssertionError))
    for name, args, want in GUEST_CALLS:
        assert getattr(gwguard, name)(*args) == want, name
    for call in (lambda: gwguard.unit_set_env({"LAN_MODE": "1"}), lambda: gwguard.unit_restore({"LAN_MODE": "0"})):
        with pytest.raises(gwguard.GwGuardError, match="гостевой"):
            call()
    ok, err = gwguard.reassert()
    assert ok is False and "гостевой" in err
    assert asked == [] and gw.calls == [], "гость дошёл до core"
    assert gw.host.files[PATH].data == UNIT_TEXT.encode()
