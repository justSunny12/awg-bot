"""`awg-bot uninstall` снимает каждый юнит, который продукт ставит (awg-bot.sh
`cmd_uninstall`, `cmd_post_uninstall`), — и тогда, когда скрипта обвязки,
который его снимал, на хосте уже нет или он отказал.

Сторож: юниты, которые пишут поставка (install/) и служба хоста
(awgbot/core/unit), — против текста снятия; юнит, который ставится, а
снятием не назван, — провал. Снятие мимо скрипта — прогоном хвоста с
журналом вызовов (обвязка tests5/scripts/_parts.py).

Цена ошибки: после uninstall оставались файл юнита обвязки маршрутизации и его
ссылка автозагрузки — на каждой загрузке юнит звал удалённый скрипт и падал, а
переустановка находила чужие следы.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests5.kit.shell import core_globals
from tests5.scripts._parts import CLI, _func, _Host, _rooted, tail_part

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
UNIT_DIR = "/etc/systemd/system/"
# Чужие юниты, которые продукт только дополняет (drop-in в <имя>.service.d) или зовёт, — не его
NOT_OURS = {"dnsmasq.service", "ssh.socket", "multi-user.target.wants", "awg-quick@"}
# юниты частей (install_unit) — снятием названы глобальными путей, а не именами
BY_PATH = {"awg-bot.service": "UNIT_PATH", "awg-core.service": "CORE_UNIT_PATH", "awg-agent.service": "AGENT_UNIT_PATH"}


def _installed() -> set[str]:
    """Имена юнитов, файлы которых продукт кладёт в /etc/systemd/system."""
    # перенос с 4.2.0 называет прежние юниты, а свой (awg-u42-back) снимает сам, до конца установки 5.0.0
    texts = [p.read_text(encoding="utf-8") for p in sorted((ROOT / "install").rglob("*.sh"))
             if not p.name.startswith("upgrade42")]
    texts += [p.read_text(encoding="utf-8") for p in sorted((ROOT / "awgbot" / "core" / "unit").glob("*.py"))]
    texts.append(CLI)
    names: set[str] = set()
    for text in texts:
        for m in re.finditer(r"/etc/systemd/system/([A-Za-z0-9@_.-]+?\.service)(?![.\w])", text):
            names.add(m.group(1))
    names |= set(BY_PATH)                                     # юниты частей — через глобальные путей
    return names - NOT_OURS


def test_the_guard_sees_the_units_the_product_puts():
    got = _installed()
    for name in ("awg-bot-routing.service", "awgbot-admin-dns.service", "awg-link@.service",
                 "awg-link-gw.service", "awg-gw-dns.service"):
        assert name in got, f"сторож не видит юнит {name}: {sorted(got)}"


def test_every_unit_the_product_puts_is_removed_by_uninstall():
    removal = _func(CLI, "cmd_uninstall") + _func(CLI, "cmd_post_uninstall")
    missing = sorted(n for n in _installed()
                     if n not in removal and not (n in BY_PATH and f'"${BY_PATH[n]}"' in removal))
    assert missing == [], f"uninstall не снимает юниты продукта: {missing}"


def _post(h: _Host, role: str, yes: bool):
    import subprocess
    prog = "\n".join(["set -uo pipefail", h.stubs(), core_globals("$R"),
                      f'DATA_DIR="{h.tmp}/data"; ETC_DIR="{h.tmp}/etc-awg-bot"',
                      f'SELF_PATH="{h.tmp}/self"', f"AWG_ROLE={role}",
                      tail_part(), _rooted(_func(CLI, "cmd_post_uninstall")),
                      "confirm() { return 0; }" if yes else "",
                      "cmd_post_uninstall"])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"})


def test_the_server_units_go_even_without_the_scripts_that_removed_them(tmp_path):
    h = _Host(tmp_path)
    for name in ("awg-bot-routing.service", "awg-link@.service"):
        h.put(UNIT_DIR + name, "[Unit]\n")
    h.put(UNIT_DIR + "multi-user.target.wants/awg-link@awglink.service", "")
    h.put(UNIT_DIR + "multi-user.target.wants/awg-bot-routing.service", "")
    r = _post(h, "server", yes=True)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert "systemctl disable --now awg-bot-routing.service" in calls, calls
    assert "systemctl disable --now awg-link@awglink.service" in calls, calls
    assert f"rm -f {UNIT_DIR}awg-bot-routing.service" in calls and f"rm -f {UNIT_DIR}awg-link@.service" in calls, calls
    assert "OK обвязка РФ-доступа снята" in r.stdout


def test_a_unit_file_alone_is_reason_enough_to_offer_the_removal(tmp_path):
    """Ни конфигов линков, ни копии скрипта, ни резолвера — только юнит: раньше хвост
    обвязку не находил вовсе и молча оставлял юнит."""
    h = _Host(tmp_path)
    h.put(UNIT_DIR + "awg-bot-routing.service", "[Unit]\n")
    r = _post(h, "server", yes=False)
    assert "Найдена обвязка РФ-доступа" in r.stderr + r.stdout, r.stdout + r.stderr
    assert not [c for c in h.calls() if "awg-bot-routing" in c], "отказ человека — юнит остаётся"


def test_the_gateway_units_go_even_without_the_scripts_that_removed_them(tmp_path):
    h = _Host(tmp_path)
    for name in ("awg-link-gw.service", "awg-gw-dns.service"):
        h.put(UNIT_DIR + name, "[Unit]\n")
    r = _post(h, "gateway", yes=True)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    for name in ("awg-link-gw.service", "awg-gw-dns.service"):
        assert f"systemctl disable --now {name}" in calls and f"rm -f {UNIT_DIR}{name}" in calls, calls
    assert "OK обвязка шлюза снята" in r.stdout


def test_units_that_are_not_there_are_not_touched(tmp_path):
    h = _Host(tmp_path)
    h.put("/usr/local/sbin/routing-host-setup.sh", "exit 0\n", exe=True)
    r = _post(h, "server", yes=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in h.calls() if c.startswith("systemctl disable --now awg-bot-routing")
                or c.startswith("systemctl disable --now awg-link")], h.calls()


def test_the_routing_values_reach_the_rollback_although_the_settings_go_first(tmp_path):
    """Каталог настроек удаляется по согласию раньше, чем снимается обвязка: значения из
    routing.env читаются до удаления и доходят до отката (своих умолчаний у скрипта нет)."""
    h = _Host(tmp_path)
    got = tmp_path / "got"
    h.put("/usr/local/sbin/routing-host-setup.sh", f'echo "${{CLIENT_SUBNET:-}} ${{AWG_IF:-}} $*" > "{got}"\n', exe=True)
    h.put(UNIT_DIR + "awg-bot-routing.service", "[Unit]\n")
    core = Path(h.tmp) / "etc-awg-bot" / "core"
    core.mkdir(parents=True)
    (core / "routing.env").write_text("# шапка\nCLIENT_SUBNET=10.8.1.0/24\nAWG_IF=awg0\nBAD=a;b\n", encoding="utf-8")
    r = _post(h, "server", yes=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert got.read_text(encoding="utf-8").split() == ["10.8.1.0/24", "awg0", "--rollback"], r.stdout + r.stderr


# ── части: юниты и пользователи ──────────────────────────────────────────────

def test_the_wiping_installer_takes_the_part_units_and_users_down_too(tmp_path):
    from tests5.scripts._parts import _wipe
    h = _Host(tmp_path)
    r = _wipe(h)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    rms = " ".join(c for c in calls if c.startswith("rm "))
    for name in ("awg-bot.service", "awg-agent.service", "awg-core.service", "awg-bot.target"):
        assert f"{UNIT_DIR}{name}" in rms, (name, rms)
    assert "systemctl disable --now awg-agent" in calls, calls
    assert "userdel awg-bot" in calls and "userdel awg-agent" in calls, calls
    assert calls.index("systemctl disable --now awg-agent") < calls.index("userdel awg-agent"), calls


def test_the_wiping_installer_leaves_an_awg_bot_account_of_a_gateway_alone(tmp_path):
    """На шлюзе части бота нет: учётная запись и юнит awg-bot — чужие, снос прошлой установки их не трогает."""
    from tests5.scripts._parts import _wipe
    h = _Host(tmp_path)
    r = _wipe(h, role="gateway")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert "userdel awg-agent" in calls and "userdel awg-bot" not in calls, calls
    assert "systemctl disable --now awg-bot" not in calls, calls
    assert not [c for c in calls if f"{UNIT_DIR}awg-bot.service" in c], calls


def test_the_wipe_with_an_unread_role_goes_through_and_keeps_the_account(tmp_path):
    """Роль прошлой установки не прочитана, а учётная запись awg-bot есть: она остаётся и названа, снос доходит до
    конца — со своими функциями установщика, без заготовок стенда."""
    from tests5.scripts._parts import _wipe
    h = _Host(tmp_path)
    r = _wipe(h, role=None, pre="getent() { return 0; }; unset -f warn ok confirm; set -e")
    assert r.returncode == 0 and "awg-bot оставлена" in r.stdout, r.stdout + r.stderr
    calls = h.calls()
    assert "userdel awg-agent" in calls and "userdel awg-bot" not in calls, calls
    assert "command not found" not in r.stderr, r.stderr


def test_the_installer_calls_no_function_of_the_main_script():
    """Установщик живёт отдельно от awg-bot.sh: функция, которая есть только там (`warn`, `ok`, `confirm`), в нём —
    «command not found» и обрыв посреди дела. Стенд такие заготовки даёт сам, поэтому — по тексту."""
    from tests5.kit.shell import flat
    from tests5.scripts._parts import INSTALLER
    defs = lambda text: set(re.findall(r"^\s*([a-z_][a-z0-9_]*)\(\)", text, re.M))      # noqa: E731
    foreign = defs(flat()) - defs(INSTALLER)
    body = "\n".join(ln for ln in INSTALLER.splitlines() if not ln.lstrip().startswith("#"))
    called = set(re.findall(r"(?:^|[;&|({]|\bthen|\belse|\bdo|\bif|!)[ \t]*([a-z_][a-z0-9_]*)(?=[ \t;)]|$)", body, re.M))
    assert {"warn", "ok"} <= foreign
    assert called & foreign == set(), called & foreign
