"""Полная обвязка после сопряжения (`gw_join_finish`) берёт из юнита обвязки строки о самом шлюзе.

Цена ошибки: повторно сопрягаемый шлюз («настроить заново», снять слот и подключить снова) уже помечен, но
прогон без ключей признания из юнита считает его непомеченным — ни статуса признанного, ни политики «метка →
аплинк» шагом обвязки, ни VPN-транзита, и юнит переписывается без строк аплинка, пока его не перезапустят руками;
у свежего шлюза их возвращает первый аплинк документом, у повторного — ничего. Маскарад и MSS туннеля со строками
политики обвязки стоят и без признания — только для помеченного трафика агента.
Строки прежнего сервера (доступы, транзит), взятые из юнита, действовали бы до документа нового; ключ из юнита,
не нашедший аплинка, не должен оставлять сопряжение без канала (линк опущен или карантин не снят).
"""
from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

import pytest

from awgbot.core.job.model import WAIT_MAX
from awgbot.core.link.gw_env import KEYS as UNIT_KEYS
from awgbot.core.link.model import JOIN_FINISH_S, GwEnv, UplinkKeys
from awgbot.core.os.applylock import ApplyLock

from tests5.core.link import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.client import CoreCaller
from tests5.kit.shcases._common import key as dummy_key
from tests5.kit.shell import SH
from tests5.kit.shcases.gw import DEV_PUB, GWE, HOST, IN, JOIN_NFT, UNIT_ENV, UP, link_conf, uplink_conf
from tests5.kit.shkit import Case, run_case

LINE_NAMES = frozenset(UNIT_KEYS.values())
REPEAT = {"CLIENT_SUBNET": "192.0.2.0/24", "LINK_IF": "awglink", "ADMIN_IPS": "192.0.2.10 192.0.2.11",
          "LAN_MODE": "1", "LAN_SUBNETS": "198.51.100.0/24", "RESOLVER": "192.0.2.1",
          "PEER_LAN_NETS": "203.0.113.0/24", "LINK_CHANNEL_PORT": "8787",
          "GATEWAY_PUBKEY": mk.PUB, "GATEWAY_PREV_PUBKEY": mk.PEER_PUB, "TG_MARK": "2", "UPLINK_TABLE": "120"}
OWN = ("GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY")
FROM_SERVER = ("CLIENT_SUBNET", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER", "PEER_LAN_NETS",
               "LINK_CHANNEL_PORT")


@pytest.fixture()
def scripts(core_system, core_gateway):
    mk.install(core_system)
    core_system.install("systemctl")
    return core_system


def _finish(agent, job):
    for _ in range(JOIN_FINISH_S // WAIT_MAX + 2):
        got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
        if got.ran is not None:
            assert got.kind == "gwjoin", got
            return got.ran
    raise AssertionError("задание gwjoin не кончилось")


def _run(scripts, core_as, *, channel_port=8443, extra=GwEnv(client_subnet="192.0.2.0/25")):
    """Полная обвязка сопряжения до итога — окружение и аргументы её прогона скрипта."""
    mk.answer(scripts, mk.GW, out="готово\n")
    agent = core_as("agent")
    job = agent.call("link.gw_join_finish", channel_port=channel_port, extra=extra).job
    outcome.assert_ran(_finish(agent, job), "ok", how="done")
    [call] = scripts.calls(mk.GW)
    return call


def _lines(call) -> dict[str, str]:
    """Строки, которые скрипт читает из окружения юнита, и признак конца сопряжения."""
    return {k: v for k, v in call.env.items() if k in LINE_NAMES or k == "JOIN_FINISH"}


# ── окружение прогона ────────────────────────────────────────────────────────
def test_a_repeat_pairing_runs_with_the_gateway_own_unit_lines_and_what_the_pairing_named(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(REPEAT))
    call = _run(scripts, core_as)
    got = _lines(call)
    for key in OWN:
        assert got.get(key) == REPEAT[key], f"строка юнита {key} не дошла до прогона: {got}"
    assert got == {**{k: REPEAT[k] for k in OWN}, "LINK_IF": "awglink", "LINK_CHANNEL_PORT": "8443",
                   "CLIENT_SUBNET": "192.0.2.0/25", "JOIN_FINISH": "1"}, got
    assert call.env.get("AWG_GW_LOCK_HELD") == "1"
    assert call.args[0] == "--apply" and call.args[1].endswith("/awglink.conf"), call.args


def test_mark_and_table_lines_of_the_unit_stay_out_of_the_run(scripts, core_as):
    """Метку и таблицу политики скрипт берёт своими постоянными: строка в юните, поставленная руками, прогоном
    сопряжения не переносится."""
    scripts.file(mk.UNIT, mk.unit_text(REPEAT))
    call = _run(scripts, core_as)
    assert "TG_MARK" not in call.env and "UPLINK_TABLE" not in call.env, call.env


def test_the_previous_server_lines_of_the_unit_stay_out_of_the_run(scripts, core_as):
    """Доступы, VPN-транзит и подсети доставляет сервер: сопряжение может быть уже с другим, и до его документа
    прогон идёт с названным сопряжением и умолчаниями, а не с прежними из юнита."""
    scripts.file(mk.UNIT, mk.unit_text(REPEAT))
    got = _lines(_run(scripts, core_as, channel_port=None, extra=GwEnv()))
    assert not [k for k in FROM_SERVER if k in got], got


def test_the_peer_subnets_named_by_the_agent_reach_the_run(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(REPEAT))
    extra = GwEnv(client_subnet="192.0.2.0/25", peer_lan_nets=("198.51.100.128/25",))
    assert _lines(_run(scripts, core_as, extra=extra))["PEER_LAN_NETS"] == "198.51.100.128/25"


def test_the_run_stays_on_the_link_the_pairing_put_up(scripts, core_as):
    """Сопряжение ставит линк под именем по умолчанию — полная обвязка идёт по нему, а не по имени из юнита."""
    scripts.file(mk.UNIT, mk.unit_text({**REPEAT, "LINK_IF": "awglink2"}))
    call = _run(scripts, core_as)
    assert _lines(call)["LINK_IF"] == "awglink" and call.args[1].endswith("/awglink.conf"), call.args


def test_a_fresh_gateway_runs_only_with_what_the_pairing_named(scripts, core_as):
    got = _lines(_run(scripts, core_as))
    assert got == {"LINK_IF": "awglink", "LINK_CHANNEL_PORT": "8443", "CLIENT_SUBNET": "192.0.2.0/25",
                   "JOIN_FINISH": "1"}, got


def test_an_unreadable_unit_ends_the_job_without_running_the_script(scripts, core_as):
    scripts.unreadable(mk.UNIT)
    mk.answer(scripts, mk.GW, out="готово\n")
    agent = core_as("agent")
    job = agent.call("link.gw_join_finish", channel_port=8443, extra=GwEnv(client_subnet="192.0.2.0/25")).job
    assert _finish(agent, job).end == "refused"
    assert scripts.calls(mk.GW) == [], "прогон пошёл без строк юнита"


def test_the_lines_are_read_after_the_uplink_transaction_it_waited_for(scripts, core_as, core_dispatcher,
                                                                         monkeypatch):
    """Транзакция аплинка пишет в юнит новые ключи признания, откат — прежние: прогон, ждавший её итога, идёт с
    тем, что она оставила, а не с ключами, которые лежали в юните, пока он ждал."""
    scripts.file(mk.UNIT, mk.unit_text(REPEAT))
    mk.answer(scripts, mk.GW, out="uplink: installed\n", has=["--uplink"])
    mk.answer(scripts, mk.GW, out="uplink: reverted\n", has=["--uplink-revert"])
    mk.answer(scripts, mk.GW, out="готово\n", has=["--apply"])
    agent = core_as("agent")
    outcome.assert_ran(agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0",
                                  keys=UplinkKeys(pub=mk.PEER_PUB, prev_pub=None), wait=5), "ok", how="installed")
    waiting = threading.Event()
    take = ApplyLock._take

    def spy(self, *args, **kwargs):                   # задание дошло до замка обвязки: ждёт итога транзакции
        waiting.set()
        return take(self, *args, **kwargs)
    monkeypatch.setattr(ApplyLock, "_take", spy)
    other = CoreCaller(core_dispatcher, "agent")
    job = other.call("link.gw_join_finish", channel_port=8443, extra=GwEnv(client_subnet="192.0.2.0/25")).job
    assert waiting.wait(30), "задание не ждёт замок обвязки"
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=False,
                                  restore=UplinkKeys(pub=mk.PUB, prev_pub=mk.PEER_PUB)), "ok", how="reverted")
    outcome.assert_ran(_finish(agent, job), "ok", how="done")
    run = [c for c in scripts.calls(mk.GW) if c.args[0] == "--apply"][-1]
    assert (run.env.get("GATEWAY_PUBKEY"), run.env.get("GATEWAY_PREV_PUBKEY")) == (mk.PUB, mk.PEER_PUB)


# ── стык с настоящим скриптом ────────────────────────────────────────────────
def _steered() -> str:
    """Конфиг аплинка, как его кладёт обвязка: строки политики дописывает настоящий uplink_render скрипта."""
    text = (Path(__file__).resolve().parents[3] / "install" / "routing-gw-setup.sh").read_text("utf-8")
    start = text.index("\nuplink_render() {") + 1
    prog = text[start:text.index("\n}\n", start) + 3] + 'TG_MARK=0x1 UPLINK_TABLE=100 uplink_render /dev/stdin /dev/stdout\n'
    r = subprocess.run([SH, "-c", prog], input=uplink_conf(), capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and "table 100" in r.stdout, r.stderr
    return r.stdout


def _script_run(tmp_path: Path, env: dict[str, str], *, uplink: str | None = "plain") -> tuple[dict, Path]:
    """Настоящий `routing-gw-setup.sh --apply` с окружением, которое дала служба хоста, на шлюзе в карантине
    сопряжения, с поднятым аплинком `awg0` (его ключ — `DEV_PUB`) или без аплинка: снимок и корень. Аплинк
    `plain` — конфиг без строк политики обвязки (туннель человека), `steered` — со строками, как его ставит обвязка."""
    seed = {IN: link_conf(), f"{GWE}/join.nft": JOIN_NFT, "/proc/sys/net/ipv4/ip_forward": "1\n"}
    if uplink:
        seed[UP] = (_steered() if uplink == "steered" else uplink_conf(), 0o600)
    case = Case("routing-gw-setup.sh", "join-env", ("--apply", IN), env=env, seed=seed,
                links=("awg0", "eth0") if uplink else ("eth0",), rules=HOST)
    snap = run_case(case, tmp_path / "sh")
    assert snap["rc"] == 0, snap["stderr"]
    return snap, Path(os.path.realpath(tmp_path / "sh")) / "fs"


def _uplink_rules(root: Path) -> list[str]:
    guard = (root / f"{GWE}/guard.nft".lstrip("/")).read_text("utf-8")
    return [ln.strip() for ln in guard.splitlines() if 'oifname "awg0"' in ln]


def _status(root: Path) -> str:
    text = (root / f"{GWE}/gateway.status".lstrip("/")).read_text("utf-8")
    return next(ln[10:] for ln in text.splitlines() if ln.startswith("GW_STATUS="))


def _quarantine_lifted_and_link_up(snap: dict, root: Path) -> None:
    assert not (root / f"{GWE}/join.nft".lstrip("/")).exists(), "карантин сопряжения остался"
    assert any(c["cmd"].endswith("up awglink") for c in snap["calls"]), "линк сопряжения не поднят"
    assert not any(c["cmd"].endswith("down awglink") for c in snap["calls"]), "линк сопряжения опущен"


def _env_for(scripts, core_as, unit: dict[str, str] | None) -> dict[str, str]:
    if unit is not None:
        scripts.file(mk.UNIT, mk.unit_text(unit))
    return _lines(_run(scripts, core_as, extra=GwEnv(client_subnet=UNIT_ENV["CLIENT_SUBNET"])))


def test_a_repeat_pairing_keeps_the_uplink_masquerade_and_mss(scripts, core_as, tmp_path):
    env = _env_for(scripts, core_as, UNIT_ENV)
    assert env["GATEWAY_PUBKEY"] == DEV_PUB
    snap, root = _script_run(tmp_path, env)
    rules = _uplink_rules(root)
    assert any(r.endswith("masquerade") for r in rules) and any("maxseg" in r for r in rules), rules
    assert _status(root) == "confirmed"
    _quarantine_lifted_and_link_up(snap, root)


@pytest.mark.parametrize("uplink, rules", [("plain", False), ("steered", True), (None, False)],
                         ids=["key_not_of_a_foreign_tunnel", "key_not_of_the_uplink", "no_uplink"])
def test_a_unit_key_that_finds_no_uplink_ends_the_pairing_as_unmarked(scripts, core_as, tmp_path, uplink, rules):
    """Ключ из юнита прежнего сопряжения не от аплинка этого устройства (или аплинка нет): конец сопряжения не
    опускает линк и снимает карантин — канал, по которому придёт документ с аплинком, жив. Маскарад и MSS — только
    на туннеле, куда обвязка сама направляет трафик (прежний аплинк со строками политики): помеченный трафик агента
    уходит в него и без признания; чужой туннель человека правил не получает."""
    env = _env_for(scripts, core_as, {**UNIT_ENV, "GATEWAY_PUBKEY": dummy_key("otherdev") if uplink else DEV_PUB})
    snap, root = _script_run(tmp_path, env, uplink=uplink)
    got = _uplink_rules(root)
    assert (bool(got), len(got)) == (rules, 2 if rules else 0), got
    assert all("meta mark 0x1 " in r for r in got), got
    assert _status(root) == "unmarked"
    _quarantine_lifted_and_link_up(snap, root)


def test_a_pairing_without_the_unit_next_to_a_standing_uplink_keeps_the_agent_talking(scripts, core_as, tmp_path):
    """Шлюз переустановлен, аплинк остался: юнита нет, ключа нет — шлюз непризнан, но маскарад и MSS на аплинке
    стоят, и бот шлюза доходит до Telegram, чтобы спросить об аплинке."""
    snap, root = _script_run(tmp_path, _env_for(scripts, core_as, None), uplink="steered")
    rules = _uplink_rules(root)
    assert any(r.endswith("masquerade") for r in rules) and any("maxseg" in r for r in rules), rules
    assert all("meta mark 0x1 " in r for r in rules), rules
    assert _status(root) == "unmarked"
    _quarantine_lifted_and_link_up(snap, root)


def test_a_fresh_gateway_is_still_unmarked_until_its_first_uplink(scripts, core_as, tmp_path):
    snap, root = _script_run(tmp_path, _env_for(scripts, core_as, None))
    assert _uplink_rules(root) == [] and _status(root) == "unmarked"
    _quarantine_lifted_and_link_up(snap, root)
