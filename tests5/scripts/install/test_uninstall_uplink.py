"""`awg-bot uninstall` на шлюзе и аплинк (awg-bot.sh `cmd_post_uninstall`): конфиг аплинка
хранит ключ устройства и привезён сервером AWG — он уходит вместе с данными, вопрос об
удалении данных его называет, а снимается он последним шагом.

Хвост исполняется во временном корне с подставными программами и журналом вызовов
(обвязка test_reserve_uninstall); ответы на вопросы — по словам вопроса.

Цена ошибки: после снятия «со всеми да» аплинк оставался включённым, а конфиг с ключом
устройства — на диске; аплинк, снятый до остальных шагов, обрывает сессию человека,
зашедшего на шлюз через VPN, и снятие остаётся на середине; аплинк, снятый без согласия
на удаление данных или у сервера AWG, — машина без связи, которую человек не просил рвать.
"""
from __future__ import annotations

import subprocess

import pytest

from tests5.kit.shell import core_globals
from tests5.scripts._parts import CLI, _func, _Host, _rooted, tail_part

pytestmark = pytest.mark.unit

CONF = "/etc/amnezia/amneziawg/awg0.conf"


def _post(h: _Host, role: str, yes: str):
    """Хвост снятия; `yes` — слова вопросов, на которые отвечают «да» (через |), пусто — на все «нет»."""
    confirm = ('confirm() { echo "ASK $1"; case "$1" in ' + yes + ') return 0 ;; esac; return 1; }') if yes \
        else 'confirm() { echo "ASK $1"; return 1; }'
    prog = "\n".join(["set -uo pipefail", h.stubs(), core_globals("$R"),
                      f'DATA_DIR="{h.tmp}/data"; ETC_DIR="{h.tmp}/etc-awg-bot"',
                      f'SELF_PATH="{h.tmp}/self"', f"AWG_ROLE={role}", "unset AWG_ZONE_SCRIPT",
                      tail_part(), _rooted(_func(CLI, "cmd_post_uninstall")), confirm, "cmd_post_uninstall"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


@pytest.fixture()
def gw(tmp_path):
    h = _Host(tmp_path)
    h.put("/etc/awg-gw/gateway.status", "GW_STATUS=confirmed\nUPLINK_IF=awg0\nLINK=up\n")
    h.put(CONF, "[Interface]\nPrivateKey = DUMMY\n")
    h.put("/usr/local/sbin/routing-gw-setup.sh", "exit 0\n", exe=True)
    return h


def _uplink_calls(h: _Host) -> list[str]:
    return [c for c in h.calls() if "awg-quick@awg0" in c or "awg0.conf" in c]


def test_the_data_question_names_the_uplink_and_a_yes_removes_it_last(gw):
    r = _post(gw, "gateway", "*аплинк*|*Снять*")
    assert r.returncode == 0, r.stderr
    asked = [ln for ln in r.stdout.splitlines() if ln.startswith("ASK ")]
    assert any("awg0" in q for q in asked), f"вопрос об удалении данных не называет аплинк: {asked}"
    calls = gw.calls()
    off = next(i for i, c in enumerate(calls) if c.startswith("systemctl disable --now awg-quick@awg0"))
    conf = next(i for i, c in enumerate(calls) if c.startswith("rm ") and CONF in c)
    harness = max(i for i, c in enumerate(calls) if "routing-gw-setup.sh" in c or "/etc/awg-gw" in c)
    assert off > harness and conf > off, f"аплинк снят не последним — оборванная сессия оставит снятие на середине: {calls}"
    assert any("awg-quick@awg0.service.d" in c for c in calls), "оверрайд юнита аплинка остался"


def test_keeping_the_data_keeps_the_uplink_and_says_so(gw):
    r = _post(gw, "gateway", "*Снять*")
    assert r.returncode == 0, r.stderr
    assert _uplink_calls(gw) == [], f"аплинк снят без согласия на удаление данных: {_uplink_calls(gw)}"
    assert any("awg0" in ln and ln.startswith("WARN") and "остаётся" in ln for ln in r.stdout.splitlines()), \
        "снятие обвязки не говорит, что аплинк с ключом устройства остаётся"


def test_no_to_everything_touches_nothing_of_the_uplink(gw):
    r = _post(gw, "gateway", "")
    assert r.returncode == 0 and _uplink_calls(gw) == []


def test_a_server_is_never_asked_about_an_uplink(gw):
    r = _post(gw, "server", "*НЕОБРАТИМО*")
    assert r.returncode == 0, r.stderr
    assert _uplink_calls(gw) == [] and "аплинк" not in r.stdout


def test_a_status_without_the_uplink_config_asks_the_plain_question(gw):
    (gw.root / CONF.lstrip("/")).unlink()
    r = _post(gw, "gateway", "*НЕОБРАТИМО*")
    assert r.returncode == 0 and _uplink_calls(gw) == []
    assert not any("awg0" in ln for ln in r.stdout.splitlines() if ln.startswith("ASK "))


def test_a_name_out_of_form_in_the_status_runs_nothing(gw):
    (gw.root / "etc/awg-gw/gateway.status").write_text("UPLINK_IF=awg0; touch DUMMY\n", encoding="utf-8")
    r = _post(gw, "gateway", "*НЕОБРАТИМО*|*аплинк*")
    assert r.returncode == 0, r.stderr
    assert not any(";" in c or "touch" in c for c in gw.calls()), gw.calls()
    assert _uplink_calls(gw) == [], "имя не по форме — такого конфига нет, снимать нечего"


# ── правило метки аплинка: PostDown конфига снимает только маршрут ────────────

RULE = "PostUp = ip rule list | grep -q \"fwmark 0x1 lookup 100\" || ip rule add fwmark 0x1 lookup 100\n"


def _rule_calls(h: _Host) -> list[str]:
    return [c for c in h.calls() if c.startswith("ip rule del fwmark")]


def test_the_mark_rule_of_the_uplink_goes_with_it(gw):
    gw.put(CONF, "[Interface]\nPrivateKey = DUMMY\nTable = off\n" + RULE + "PostDown = ip route del default dev %i table 100\n")
    r = _post(gw, "gateway", "*аплинк*|*Снять*")
    assert r.returncode == 0, r.stderr
    calls = gw.calls()
    rule = [i for i, c in enumerate(calls) if c == "ip rule del fwmark 0x1 lookup 100"]
    off = next(i for i, c in enumerate(calls) if c.startswith("systemctl disable --now awg-quick@awg0"))
    assert rule and rule[0] > off, f"правило метки аплинка осталось или снято до остановки аплинка: {calls}"
    assert len(rule) <= 8, "снятие правила не должно крутиться без конца"


def test_no_rule_in_the_config_means_no_rule_is_touched(gw):
    r = _post(gw, "gateway", "*аплинк*|*Снять*")
    assert r.returncode == 0, r.stderr
    assert _rule_calls(gw) == []


def test_a_rule_out_of_form_in_the_config_runs_nothing(gw):
    gw.put(CONF, "[Interface]\nPostUp = ip rule add fwmark 0x1 lookup 100; touch DUMMY\n")
    r = _post(gw, "gateway", "*аплинк*|*Снять*")
    assert r.returncode == 0, r.stderr
    assert _rule_calls(gw) == [] and not any("touch" in c for c in gw.calls()), gw.calls()


def test_keeping_the_data_keeps_the_mark_rule(gw):
    gw.put(CONF, "[Interface]\nTable = off\n" + RULE)
    r = _post(gw, "gateway", "*Снять*")
    assert r.returncode == 0, r.stderr
    assert _rule_calls(gw) == []


# ── шлюз не отмечен: имени аплинка в статусе нет, его выдаёт оверрайд обвязки ──

UNMARKED = "GW_STATUS=unmarked\nUPLINK=none\nUPLINK_IF=\nLINK=up\n"


def _override(h: _Host, name: str) -> None:
    h.put(f"/etc/systemd/system/awg-quick@{name}.service.d/awg-gw.conf", "[Unit]\nStartLimitIntervalSec=0\n")


def _asked(r) -> list[str]:
    return [ln for ln in r.stdout.splitlines() if ln.startswith("ASK ")]


def _hint(r) -> list[str]:
    """Предупреждение «аплинк не узнан»: команда снятия юнита аплинка руками — шаблоном."""
    return [ln for ln in r.stdout.splitlines() if ln.startswith("WARN ") and "awg-quick@<" in ln]


@pytest.fixture()
def unmarked(gw):
    gw.put("/etc/awg-gw/gateway.status", UNMARKED)
    gw.put(CONF, "[Interface]\nPrivateKey = DUMMY\nTable = off\n" + RULE)
    return gw


@pytest.mark.parametrize("status", [UNMARKED, None])
def test_one_override_of_the_harness_names_the_uplink_and_it_goes_last(unmarked, status):
    """Статус без имени аплинка (или без файла статуса) и один оверрайд обвязки — аплинк назван в
    вопросе о данных и снят последним, с правилом метки из его PostUp."""
    if status is None:
        (unmarked.root / "etc/awg-gw/gateway.status").unlink()
    _override(unmarked, "awg0")
    r = _post(unmarked, "gateway", "*аплинк*|*Снять*")
    assert r.returncode == 0, r.stderr
    assert any("awg0" in q for q in _asked(r)), f"вопрос об удалении данных не называет аплинк: {_asked(r)}"
    assert _hint(r) == []
    calls = unmarked.calls()
    off = next(i for i, c in enumerate(calls) if c.startswith("systemctl disable --now awg-quick@awg0"))
    conf = next(i for i, c in enumerate(calls) if c.startswith("rm ") and CONF in c)
    harness = max(i for i, c in enumerate(calls) if "routing-gw-setup.sh" in c or "/etc/awg-gw" in c)
    assert harness < off < conf, f"аплинк снят не последним: {calls}"
    rule = [i for i, c in enumerate(calls) if c == "ip rule del fwmark 0x1 lookup 100"]
    assert rule and rule[0] > off, f"правило метки аплинка осталось: {calls}"
    assert any("awg-quick@awg0.service.d" in c for c in calls), "оверрайд юнита аплинка остался"


def test_one_override_and_kept_data_keep_the_uplink(unmarked):
    _override(unmarked, "awg0")
    r = _post(unmarked, "gateway", "*Снять*")
    assert r.returncode == 0, r.stderr
    assert _uplink_calls(unmarked) == [] and _rule_calls(unmarked) == []


def test_several_overrides_touch_nothing_and_say_what_to_remove(unmarked):
    _override(unmarked, "awg0")
    _override(unmarked, "awg1")
    r = _post(unmarked, "gateway", "*НЕОБРАТИМО*|*аплинк*|*Снять*")
    assert r.returncode == 0, r.stderr
    assert _uplink_calls(unmarked) == [] and _rule_calls(unmarked) == []
    assert not any("awg-quick@awg1" in c for c in unmarked.calls()), unmarked.calls()
    assert not any("awg0" in q or "awg1" in q for q in _asked(r)), _asked(r)
    hint = _hint(r)
    assert len(hint) == 1 and "awg0" in hint[0] and "awg1" in hint[0], r.stdout


@pytest.mark.parametrize("name", ["awg0123456789abcd", "-awg0"])
def test_a_name_out_of_form_in_the_override_touches_nothing(unmarked, name):
    unmarked.put(f"/etc/amnezia/amneziawg/{name}.conf", "[Interface]\nPrivateKey = DUMMY\n" + RULE)
    _override(unmarked, name)
    r = _post(unmarked, "gateway", "*НЕОБРАТИМО*|*аплинк*|*Снять*")
    assert r.returncode == 0, r.stderr
    assert not any(name in c for c in unmarked.calls()), unmarked.calls()
    assert _rule_calls(unmarked) == [] and not any(name in q for q in _asked(r))
    assert len(_hint(r)) == 1, r.stdout


def test_no_override_and_no_name_ask_the_plain_question(unmarked):
    r = _post(unmarked, "gateway", "*НЕОБРАТИМО*|*Снять*")
    assert r.returncode == 0, r.stderr
    assert _uplink_calls(unmarked) == [] and _hint(r) == []
    assert not any("awg0" in q for q in _asked(r))


def test_the_name_in_the_status_wins_over_the_overrides(gw):
    """Статус с именем — как прежде: оверрайды других интерфейсов не спрашиваются и не трогаются."""
    _override(gw, "awg0")
    _override(gw, "awg1")
    r = _post(gw, "gateway", "*аплинк*|*Снять*")
    assert r.returncode == 0, r.stderr
    assert any("awg0" in q for q in _asked(r)) and _hint(r) == []
    assert any(c.startswith("systemctl disable --now awg-quick@awg0") for c in gw.calls())
    assert not any("awg-quick@awg1" in c for c in gw.calls()), gw.calls()
