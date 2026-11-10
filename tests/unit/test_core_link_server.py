"""core: группа `link` — линки стороны сервера под core: линк слота до шлюза
(`core/link/slot.py`, скрипт `routing-link-setup.sh`, операция `slot_run`) и
линк пары резерва (`core/link/pair.py`, скрипт `reserve-pair-setup.sh`,
операция `pair_run`); общий прогон — `core/link/run.py`.

Хост — подставной (`core_inproc`): скрипт — его ответ, запуск — шаг журнала с
аргументами, окружением и сроком, которые назвал core. Отдельно — настоящий
хост над скриптом-заглушкой во временном каталоге (окружение процесса до
скрипта не доходит) и настоящий скрипт линка пары под подставными командами.

Цена ошибки:
- режим вне перечня (`--apply`, `--down`) или чужой ключ окружения
  (`CONF_DIR`, `GW_CONF_OUT`, `PATH`) дошёл до скрипта — он работает от root и
  пишет конфиги туда, куда сказано;
- значение не по форме (перевод строки в подсети, имени, ключе) — лишняя
  строка конфига AWG, `PostUp` исполняет awg-quick от root;
- окружение агента унаследовано — токен бота в окружении скрипта и его
  потомков, а переменная агента (`LINK_PORT`) меняет линк;
- ключ в выводе скрипта ушёл агенту в журнал и в сообщение человеку;
- значения приглашения (ключи второй стороны) потеряны чисткой вывода —
  приглашение не собирается; закрытый ключ своей стороны ушёл агенту;
- срок или занятый замок не названы — агент ждёт ответа дольше класса и не
  знает исхода; два прогона скрипта одного линка разом портят конфиги.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.common import timeouts
from awgbot.core.link import api as link_api
from awgbot.core.link import pair as P
from awgbot.core.link import run as R
from awgbot.core.link import slot as S
from awgbot.core.link.model import ENV_LINES, OUT_MAX, SLOT_ENV_VALUE, EnvLine, PairScript, Script, SlotEnvLine
from awgbot.core.os.host import Done, LinuxHost
from awgbot.infra import coreclient
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from tests.corekit import SCRIPTS
from tests.unit.test_reserve_pair_script import OBF, PID, _Host, _k

pytestmark = pytest.mark.unit

SLOT = SCRIPTS + S.SCRIPT
PAIR = SCRIPTS + P.SCRIPT
KEY = _k("peerpub")                                   # заглушка вида ключа WireGuard
SLOT_ENV = {"LINK_IF": "awglink2", "LINK_PORT": "8443", "LINK_CIDR": "10.99.99.4/30",
            "ENDPOINT_HOST": "vpn.example.org", "LINK_KEEPALIVE": "25-35"}
PAIR_ENV = {"PAIR_IF": "awgpair", "PAIR_CIDR": "10.99.98.0/30", "PAIR_PORT": "47101", "PAIR_ID": PID}
STAGE_OUT = (f"PAIR_VPS_PRIV={_k('vpspriv')}\nPAIR_VPS_PUB={_k('vpspub')}\nPAIR_PEER_PRIV={_k('peerpriv')}\n"
             f"PAIR_PEER_PUB={_k('peerpub')}\n" + "".join(f"{k}={v}\n" for k, v in OBF.items()) + "stage: ok\n")
HOST_TIMEOUT = ApiError("failed", {"cmd": "script", "why": "timeout", "tail": ""})


def _slot(env=None):
    return tuple(SlotEnvLine(k, v) for k, v in (SLOT_ENV if env is None else env).items())


def _pair(env=None):
    return tuple(EnvLine(k, v) for k, v in (PAIR_ENV if env is None else env).items())


def _runs(core, script):
    return [e for e in core.host.events if e.kind == "run" and e.argv[0] == script]


def _refusal(call) -> RemoteError:
    with pytest.raises(RemoteError) as ei:
        call()
    return ei.value


# ── договор ──────────────────────────────────────────────────────────────────

def test_both_operations_are_script_class_actions_and_fit_the_class():
    """Замок и срок скрипта вместе с добиванием снятого по сроку — внутри
    класса «скрипт»: ответ о сроке успевает уйти до потолка клиента."""
    from awgbot.core.os.host import TERM_GRACE_S
    ops = ops_of(link_api.Api, "link")
    for name in ("slot_run", "pair_run"):
        assert kind_of(ops[name]) == "act" and time_ms(ops[name]) == int(timeouts.LOCAL_SCRIPT * 1000), name
    assert R.SCRIPT_S == 110.0 and R.LOCK_WAIT_S == 5.0
    assert R.LOCK_WAIT_S + R.SCRIPT_S + TERM_GRACE_S < timeouts.LOCAL_SCRIPT


def test_the_key_lists_are_what_the_scripts_read():
    """Перечень ключей — только те, что скрипт читает из окружения: ключ,
    которого скрипт не знает, в перечне — мёртвый вход в окружение root."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "install"
    for forms, script in ((S.FORMS, S.SCRIPT), (P.FORMS, P.SCRIPT)):
        text = (root / script).read_text(encoding="utf-8")
        for key in forms:
            assert "${" + key + ":-" in text or "$" + key in text, (script, key)
    assert len(S.FORMS) <= ENV_LINES and len(P.FORMS) <= ENV_LINES


# ── линк слота ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["reassert", "adopt", "join-stage", "join-revert", "join-drop", "rekey", "rollback",
                                  "rekey-stage", "rekey-commit", "rekey-revert", "rekey-drop"])
def test_a_slot_mode_runs_the_script_with_the_named_environment_only(core_inproc, monkeypatch, mode):
    """Скрипт — из каталога поставки core, режим — аргументом, окружение —
    ровно названное агентом и каталог конфигов core; срок — 110 с. Переменные
    процесса (токен, чужой `LINK_PORT`) в окружение запуска не попадают."""
    from awgbot.common import config
    monkeypatch.setenv("BOT_TOKEN", "DUMMY-TOKEN")
    monkeypatch.setenv("LINK_PORT", "1")
    monkeypatch.setenv("GW_CONF_OUT", "/nonexistent/gw.conf")
    got = coreclient.link().slot_run(mode, _slot())
    assert got == Script(True, "", "")
    (run,) = _runs(core_inproc, SLOT)
    assert run.argv == (SLOT, f"--{mode}") and run.stdin is None and run.timeout == R.SCRIPT_S
    assert run.env == {**SLOT_ENV, "CONF_DIR": config.AWG_DIR}


def test_the_slot_result_word_is_the_last_result_line(core_inproc):
    core_inproc.host.on((SLOT, "--rekey-stage"), Done(0, "── шаг\nrekey: staged\n", ""))
    core_inproc.host.on((SLOT, "--join-revert"), Done(0, "join: nothing\n", ""))
    assert coreclient.link().slot_run("rekey-stage", _slot()) == Script(True, "staged", "── шаг\nrekey: staged")
    assert coreclient.link().slot_run("join-revert", _slot()).how == "nothing"


def test_a_slot_script_refusal_is_ok_false_with_its_error_line(core_inproc):
    """Отказ скрипта — не отказ операции: вывод (stdout, затем stderr) уходит агенту."""
    core_inproc.host.on((SLOT,), Done(1, "ОШИБКА: порт 8443 занят кем-то другим\n", "ss: noise\n"))
    got = coreclient.link().slot_run("join-stage", _slot({**SLOT_ENV, "JOIN_ID": PID, "JOIN_PREV": "1"}))
    assert not got.ok and got.how == "" and "ОШИБКА: порт 8443 занят" in got.out and got.out.endswith("ss: noise")


def test_a_slot_script_over_its_ceiling_is_named_in_words(core_inproc):
    core_inproc.host.on((SLOT,), HOST_TIMEOUT)
    assert coreclient.link().slot_run("rekey-commit", _slot()) == Script(
        False, "", "скрипт routing-link-setup.sh не отработал за 110 с")


def test_another_host_refusal_of_the_slot_script_is_not_hidden(core_inproc):
    core_inproc.host.on((SLOT,), ApiError("unavailable", {"cmd": S.SCRIPT}))
    assert _refusal(lambda: coreclient.link().slot_run("adopt", _slot())).name == "unavailable"


@pytest.mark.parametrize("mode", ["apply", "down", "plan", "--rekey", "status", ""])
def test_a_slot_mode_outside_the_list_never_reaches_the_script(core_inproc, mode):
    with pytest.raises(ValueError):
        coreclient.link().slot_run(mode, _slot())     # type: ignore[arg-type]
    e = _refusal(lambda: core_inproc.call("link.slot_run", {"mode": mode, "env": []}))
    assert e.name == "invalid", e
    assert _runs(core_inproc, SLOT) == []


@pytest.mark.parametrize("key", ["CONF_DIR", "GW_CONF_OUT", "UNIT_TEMPLATE", "_APP_YAML", "CLIENT_SUBNET", "ROUTING_TABLE",
                                 "LINK_VPS_ADDR", "PATH", "LD_PRELOAD", "LAN_MODE", "PAIR_PRIV", "link_if"])
def test_a_slot_environment_key_outside_the_list_is_refused_before_the_script(core_inproc, key):
    e = _refusal(lambda: coreclient.link().slot_run("rekey-stage", _slot({**SLOT_ENV, key: "1"})))
    assert e.name == "invalid" and e.data["why"] == "unknown" and e.data["path"] == f"env.{key[:16]}", e.data
    assert _runs(core_inproc, SLOT) == []


@pytest.mark.parametrize("key, value", [
    ("LINK_IF", "awglink\nPostUp = id"), ("LINK_IF", "-awglink"), ("LINK_IF", "a" * 16), ("LINK_IF", ""),
    ("LINK_PORT", "0"), ("LINK_PORT", "70000"), ("LINK_PORT", "443\n"), ("LINK_PORT", "0443"),
    ("LINK_CIDR", "10.99.99.1/30"), ("LINK_CIDR", "10.99.99.0/31"), ("LINK_CIDR", "10.99.99.0"),
    ("LINK_CIDR", "10.99.99.0/30\nPreUp = id"), ("LINK_CIDR", "fd00::/126"),
    ("ENDPOINT_HOST", "vpn.example.org;id"), ("ENDPOINT_HOST", "-vpn"), ("ENDPOINT_HOST", "a b"),
    ("LINK_KEEPALIVE", "25-35-45"), ("LINK_KEEPALIVE", "abc"), ("LINK_KEEPALIVE", ""),
    ("PEER_LAN_NETS", "10.241.0.0/16,10.242.0.0/16"), ("PEER_LAN_NETS", "10.241.0.0/16\n10.242.0.0/16"),
    ("PEER_LAN_NETS", "10.241.0.0/40"), ("PEER_LAN_NETS", "10.241.0.0/16  10.242.0.0/16"),
    ("JOIN_ID", "0123"), ("JOIN_ID", "0123456789ABCDEF"), ("JOIN_ID", PID + "\n"),
    ("JOIN_PREV", "yes"), ("JOIN_PREV", "2"),
    ("LINK_I1", "<b 0xc7>\nPostUp = id"), ("LINK_I1", "<b 0xc7>\t"), ("LINK_I1", "<b к>"), ("LINK_I1", ""),
])
def test_a_slot_value_out_of_its_key_shape_is_refused_before_the_script(core_inproc, key, value):
    e = _refusal(lambda: coreclient.link().slot_run("rekey-stage", _slot({**SLOT_ENV, key: value})))
    assert e.name == "invalid" and e.data == {"path": f"env.{key}", "why": "shape"}, e.data
    assert _runs(core_inproc, SLOT) == []


def test_every_slot_key_by_its_shape_reaches_the_script(core_inproc):
    """I1 — строка длиннее обычной строки окружения (теги и hex целого пакета)."""
    i1 = "<b 0x" + "c7" * 1500 + "><r 16><c><t>"
    env = {**SLOT_ENV, "PEER_LAN_NETS": "10.241.0.0/16 10.242.0.0/16", "JOIN_ID": PID, "JOIN_PREV": "1", "LINK_I1": i1}
    assert set(env) == set(S.FORMS) and 1024 < len(i1) <= SLOT_ENV_VALUE
    assert coreclient.link().slot_run("rekey-stage", _slot(env)).ok
    (run,) = _runs(core_inproc, SLOT)
    assert {k: run.env[k] for k in env} == env


def test_a_slot_key_named_twice_is_refused(core_inproc):
    lines = _slot() + (SlotEnvLine("LINK_PORT", "9443"),)
    e = _refusal(lambda: coreclient.link().slot_run("rekey", lines))
    assert e.data == {"path": "env.LINK_PORT", "why": "twice"} and _runs(core_inproc, SLOT) == []


def test_a_key_printed_by_the_slot_script_does_not_leave_core(core_inproc):
    """`awg` при ошибке формата печатает строку конфига как есть — с ключом."""
    core_inproc.host.on((SLOT,), Done(1, f"PrivateKey = {KEY}\nОШИБКА: линк не поднялся\n",
                                      f"Line unrecognized: `PresharedKey={_k('psk')}'\n"))
    got = coreclient.link().slot_run("rekey-commit", _slot())
    assert not got.ok and KEY not in got.out and _k("psk") not in got.out and "DUMMY" not in got.out, got.out
    assert "ОШИБКА: линк не поднялся" in got.out and "<key>" in got.out


def test_a_long_slot_output_is_cut_to_its_tail(core_inproc):
    core_inproc.host.on((SLOT,), Done(0, "шаг\n" * (OUT_MAX // 2) + "rekey: dropped\n", ""))
    got = coreclient.link().slot_run("rekey-drop", _slot())
    assert len(got.out) == OUT_MAX and got.out.endswith("rekey: dropped") and got.how == "dropped"


def test_a_second_slot_run_waits_for_the_lock_and_is_told_busy(core_inproc, monkeypatch):
    """Два прогона скрипта линка слота разом не идут: второй ждёт замок свой
    срок и получает `busy` — скрипт второй раз не запущен; после первого — идёт."""
    monkeypatch.setattr(R, "LOCK_WAIT_S", 0.2)        # замок собирается с core при первом вызове
    started, release = threading.Event(), threading.Event()

    def slow(argv, stdin):
        started.set()
        assert release.wait(10)
        return Done(0, "rekey: committed\n", "")
    core_inproc.host.on((SLOT, "--rekey-commit"), slow)
    first: list[Script] = []
    t = threading.Thread(target=lambda: first.append(coreclient.link().slot_run("rekey-commit", _slot())))
    t.start()
    try:
        assert started.wait(10)
        e = _refusal(lambda: coreclient.link().slot_run("rekey-drop", _slot()))
        assert e.name == "busy" and e.data["why"] == "lock" and e.data["what"] == "link.slot", e.data
        assert coreclient.link().pair_run("rollback", _pair()).ok, "замок линка слота занял и линк пары"
        other = {**SLOT_ENV, "LINK_IF": "awglink7"}
        assert coreclient.link().slot_run("rekey-drop", _slot(other)).ok, "шаг одного слота ждёт чужой слот"
    finally:
        release.set()
        t.join(10)
    assert first and first[0].how == "committed"
    assert [r.argv[1] for r in _runs(core_inproc, SLOT)] == ["--rekey-commit", "--rekey-drop"]   # второй — чужого слота
    assert coreclient.link().slot_run("rekey-drop", _slot()).ok


def test_without_the_scripts_directory_both_are_unavailable():
    from tests.corekit import FakeHost
    host = FakeHost()
    for call in (lambda: S.Slot(host, scripts=None, conf_dir="/etc/amnezia/amneziawg").run("rekey", _slot()),
                 lambda: P.Pair(host, scripts=None, conf_dir="/etc/amnezia/amneziawg").run("rollback", _pair())):
        with pytest.raises(ApiError) as ei:
            call()
        assert ei.value.name == "unavailable" and ei.value.data == {"why": "scripts"}
    assert host.events == []


# ── настоящий хост: окружение процесса до скрипта не доходит ──────────────────

def _stub_script(folder, name: str, body: str) -> str:
    path = folder / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return f"{folder}/"


def test_the_real_host_gives_the_script_no_environment_of_the_process(tmp_path, monkeypatch):
    """Скрипт-заглушка печатает своё окружение: в нём названное агентом,
    каталог конфигов и системные `PATH` и локаль — и ничего из окружения
    процесса core (токен, переменные скрипта, заданные «снаружи»)."""
    monkeypatch.setenv("BOT_TOKEN", "DUMMY-TOKEN")
    monkeypatch.setenv("LINK_PORT", "1")
    monkeypatch.setenv("PAIR_PSK", "DUMMY-PSK")
    monkeypatch.setenv("_APP_YAML", "/nonexistent/app.yaml")
    scripts = _stub_script(tmp_path, S.SCRIPT, 'echo "mode=$1"\nenv\n')
    _stub_script(tmp_path, P.SCRIPT, 'echo "mode=$1"\nenv\n')
    host = LinuxHost(scripts=(scripts,))
    got = S.Slot(host, scripts=scripts, conf_dir="/etc/amnezia/amneziawg").run("reassert", _slot())
    seen = dict(ln.split("=", 1) for ln in got.out.splitlines() if "=" in ln)
    assert got.ok and seen.pop("mode") == "--reassert"
    for own in ("PWD", "SHLVL", "_", "OLDPWD"):       # что добавляет сама оболочка
        seen.pop(own, None)
    assert seen == {**SLOT_ENV, "CONF_DIR": "/etc/amnezia/amneziawg", "PATH": seen["PATH"], "LANG": "C", "LC_ALL": "C"}
    assert "DUMMY" not in got.out and "/nonexistent" not in got.out
    paired = P.Pair(host, scripts=scripts, conf_dir="/etc/amnezia/amneziawg").run("rollback", _pair())
    assert paired.ok and "DUMMY" not in paired.out and "PAIR_PSK" not in paired.out and "LINK_PORT" not in paired.out


def test_the_real_host_stops_a_script_over_its_ceiling(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "SCRIPT_S", 0.3)
    scripts = _stub_script(tmp_path, S.SCRIPT, "sleep 30\n")
    got = S.Slot(LinuxHost(scripts=(scripts,)), scripts=scripts, conf_dir="/etc/amnezia/amneziawg").run("adopt", _slot())
    assert got == Script(False, "", "скрипт routing-link-setup.sh не отработал за 0 с")


# ── линк пары ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["stage", "join", "set-peer", "rekey-stage", "rekey-commit", "rekey-drop", "rollback"])
def test_a_pair_mode_runs_the_script_with_the_named_environment_only(core_inproc, monkeypatch, mode):
    from awgbot.common import config
    monkeypatch.setenv("BOT_TOKEN", "DUMMY-TOKEN")
    monkeypatch.setenv("PAIR_PSK", KEY)
    monkeypatch.setenv("SELF_PATH", "/nonexistent/self.sh")
    got = coreclient.link().pair_run(mode, _pair())
    assert got == PairScript(True, "", "", ())
    (run,) = _runs(core_inproc, PAIR)
    assert run.argv == (PAIR, f"--{mode}") and run.stdin is None and run.timeout == R.SCRIPT_S
    assert run.env == {**PAIR_ENV, "CONF_DIR": config.AWG_DIR}


def test_the_keys_go_to_the_pair_script_by_the_environment_and_never_by_arguments(core_inproc):
    env = {**PAIR_ENV, "PAIR_PRIV": _k("priv"), "PAIR_PEER_PUB": _k("pub"), "PAIR_PSK": _k("psk"),
           "PAIR_ENDPOINT": "vpn.example.org:47101", **OBF}
    assert set(env) == set(P.FORMS)
    assert coreclient.link().pair_run("set-peer", _pair(env)).ok
    (run,) = _runs(core_inproc, PAIR)
    assert run.argv == (PAIR, "--set-peer") and {k: run.env[k] for k in env} == env
    assert not [e for e in core_inproc.host.events if e.kind == "write"], "файл с ключом на диске core"


def test_stage_hands_the_values_for_the_other_side_and_no_key_in_the_output(core_inproc):
    """Значения приглашения — отдельным полем по перечню и форме; закрытого
    ключа своей стороны среди них нет; вывод — без единого ключа."""
    core_inproc.host.on((PAIR, "--stage"), Done(0, STAGE_OUT, ""))
    got = coreclient.link().pair_run("stage", _pair())
    values = {ln.key: ln.value for ln in got.values}
    assert got.ok and got.how == "ok"
    assert values == {"PAIR_VPS_PUB": _k("vpspub"), "PAIR_PEER_PRIV": _k("peerpriv"), "PAIR_PEER_PUB": _k("peerpub"), **OBF}
    assert "DUMMY" not in got.out and "PAIR_VPS_PRIV=<key>" in got.out and "stage: ok" in got.out


def test_rekey_stage_hands_the_shared_key_too(core_inproc):
    core_inproc.host.on((PAIR, "--rekey-stage"),
                        Done(0, STAGE_OUT.replace("stage: ok", f"PAIR_PSK={_k('psk')}\nrekey: staged"), ""))
    got = coreclient.link().pair_run("rekey-stage", _pair())
    assert got.how == "staged" and {ln.key: ln.value for ln in got.values}["PAIR_PSK"] == _k("psk")
    assert "DUMMY" not in got.out


@pytest.mark.parametrize("line", ["PAIR_PEER_PRIV=short", "PAIR_PEER_PUB=" + "A" * 43 + "=x", "JC=5;id", "H1=1-2-3",
                                  "PAIR_PSK= ", "EXTRA=1", "PATH=/tmp"])
def test_a_value_out_of_its_shape_or_list_is_not_handed_on(core_inproc, line):
    core_inproc.host.on((PAIR, "--stage"), Done(0, line + "\nstage: ok\n", ""))
    assert coreclient.link().pair_run("stage", _pair()).values == ()


def test_a_failed_pair_script_hands_no_values(core_inproc):
    """Отказ на полпути (ключи напечатаны, линк не поднялся) — значений нет,
    причина — в выводе, ключей в нём нет."""
    core_inproc.host.on((PAIR,), Done(1, STAGE_OUT + "ОШИБКА: линк пары не поднялся\n", "awg-quick: noise\n"))
    got = coreclient.link().pair_run("stage", _pair())
    assert not got.ok and got.values == () and "ОШИБКА: линк пары не поднялся" in got.out and "DUMMY" not in got.out


def test_a_pair_script_over_its_ceiling_is_named_in_words(core_inproc):
    core_inproc.host.on((PAIR,), HOST_TIMEOUT)
    assert coreclient.link().pair_run("join", _pair()) == PairScript(
        False, "", "скрипт reserve-pair-setup.sh не отработал за 110 с", ())


@pytest.mark.parametrize("mode", ["rekey-revert", "adopt", "reassert", "down", "status", "--stage", ""])
def test_a_pair_mode_outside_the_list_never_reaches_the_script(core_inproc, mode):
    with pytest.raises(ValueError):
        coreclient.link().pair_run(mode, _pair())     # type: ignore[arg-type]
    assert _refusal(lambda: core_inproc.call("link.pair_run", {"mode": mode, "env": []})).name == "invalid"
    assert _runs(core_inproc, PAIR) == []


@pytest.mark.parametrize("key", ["CONF_DIR", "UNIT", "SELF_PATH", "_APP_YAML", "PAIR_KEEPALIVE", "PAIR_PEER_ADDR",
                                 "PAIR_SELF_ADDR", "PATH", "LINK_IF", "Jc"])
def test_a_pair_environment_key_outside_the_list_is_refused_before_the_script(core_inproc, key):
    e = _refusal(lambda: coreclient.link().pair_run("join", _pair({**PAIR_ENV, key: "1"})))
    assert e.name == "invalid" and e.data["why"] == "unknown", e.data
    assert _runs(core_inproc, PAIR) == []


@pytest.mark.parametrize("key, value", [
    ("PAIR_IF", "awgpair\nPostUp = id"), ("PAIR_IF", ".awgpair"),
    ("PAIR_CIDR", "10.99.98.1/30"), ("PAIR_CIDR", "10.99.98.0/30\nPostUp = id"),
    ("PAIR_PORT", "0"), ("PAIR_PORT", "65536"), ("PAIR_PORT", "47101 "),
    ("PAIR_ID", "нет"), ("PAIR_ID", "0123456789abcdef0"),
    ("PAIR_PRIV", "DUMMY"), ("PAIR_PRIV", KEY + "\nPostUp = id"), ("PAIR_PRIV", KEY[:-1] + "!"),
    ("PAIR_PEER_PUB", "A" * 44), ("PAIR_PSK", KEY + "="), ("PAIR_PSK", ""),
    ("PAIR_ENDPOINT", "vpn.example.org"), ("PAIR_ENDPOINT", "vpn.example.org:0"), ("PAIR_ENDPOINT", "vpn example:1"),
    ("PAIR_ENDPOINT", "vpn.example.org:47101\nPostUp = id"), ("PAIR_ENDPOINT", "[fd00::1]:47101"),
    ("JC", "5\nPostUp = id"), ("H1", "100-200-300"), ("S1", "-5"), ("JMAX", "1" * 11),
])
def test_a_pair_value_out_of_its_key_shape_is_refused_before_the_script(core_inproc, key, value):
    e = _refusal(lambda: coreclient.link().pair_run("join", _pair({**PAIR_ENV, key: value})))
    assert e.name == "invalid" and e.data == {"path": f"env.{key}", "why": "shape"}, e.data
    assert _runs(core_inproc, PAIR) == []


def test_a_second_pair_run_waits_for_the_lock_and_is_told_busy(core_inproc, monkeypatch):
    monkeypatch.setattr(R, "LOCK_WAIT_S", 0.2)
    started, release = threading.Event(), threading.Event()

    def slow(argv, stdin):
        started.set()
        assert release.wait(10)
        return Done(0, "rekey: committed\n", "")
    core_inproc.host.on((PAIR, "--rekey-commit"), slow)
    t = threading.Thread(target=lambda: coreclient.link().pair_run("rekey-commit", _pair()))
    t.start()
    try:
        assert started.wait(10)
        e = _refusal(lambda: coreclient.link().pair_run("rekey-drop", _pair()))
        assert e.name == "busy" and e.data["why"] == "lock" and e.data["what"] == "link.pair", e.data
        assert coreclient.link().slot_run("reassert", _slot()).ok, "замок линка пары занял и линк слота"
    finally:
        release.set()
        t.join(10)
    assert [r.argv[1] for r in _runs(core_inproc, PAIR)] == ["--rekey-commit"]


# ── настоящий скрипт линка пары за подставным хостом ─────────────────────────

@pytest.fixture()
def real_pair(core_inproc, tmp_path):
    """Запуск скрипта линка пары уходит настоящему скрипту под подставными
    командами (`_Host` из его набора); пути конфигов и юнита — каталога теста:
    core называет свой `CONF_DIR`, тест подменяет его каталогом теста."""
    box = _Host(tmp_path)

    def run(argv, stdin):
        env = {k: v for k, v in core_inproc.host.events[-1].env.items() if k != "CONF_DIR"}
        r = box.run(argv[1], **env)
        return Done(r.returncode, r.stdout, r.stderr)
    core_inproc.host.on((PAIR,), run)
    return box


def test_the_real_stage_gives_an_invitation_worth_of_values(real_pair):
    got = coreclient.link().pair_run("stage", _pair())
    values = {ln.key: ln.value for ln in got.values}
    conf = real_pair.text()
    assert got.ok and got.how == "ok", got.out
    assert set(values) == {"PAIR_VPS_PUB", "PAIR_PEER_PRIV", "PAIR_PEER_PUB", *OBF}
    assert f"PublicKey = {values['PAIR_PEER_PUB']}" in conf and f"# awg-bot: пара {PID}" in conf
    assert "DUMMY" not in got.out, "ключ в выводе для человека"
    # закрытый ключ своей стороны лёг в конфиг и агенту не ушёл
    priv = next(ln.split(" = ", 1)[1] for ln in conf.splitlines() if ln.startswith("PrivateKey"))
    assert priv not in values.values()


def test_the_real_join_takes_the_keys_from_the_environment_and_refuses_in_its_own_words(real_pair):
    env = {**PAIR_ENV, "PAIR_PRIV": _k("priv"), "PAIR_PEER_PUB": _k("pub"),
           "PAIR_ENDPOINT": "vpn.example.org:47101", **OBF}
    got = coreclient.link().pair_run("join", _pair(env))
    assert got.ok and got.how == "ok" and got.values == (), got.out
    assert f"PrivateKey = {_k('priv')}" in real_pair.text() and "Endpoint = vpn.example.org:47101" in real_pair.text()
    real_pair.up_fail(2)
    bad = coreclient.link().pair_run("rekey-commit", _pair())
    assert not bad.ok and "ОШИБКА: нет " in bad.out, bad.out
