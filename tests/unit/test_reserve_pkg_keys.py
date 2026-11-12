"""Сторож перечня ключей настроек пакета переезда: что едет резерву.

Перечень пакета нынешнего дерева (источники таблицы `conftable.MAP`) равен перечню
выпуска 4.2.0 с заменами — каждая замена поимённо в `REPLACED` ниже. Перечень 4.2.0
заморожен здесь и сверяется с кодом тега, когда тег есть. Второй сторож — полнота:
каждый ключ каталога настроек (файлы `conf/` репозитория и ключи, которые читает
код) либо едет, либо назван в перечне «не едет» `NOT_SHIPPED`.

Цена ошибки: ключ, молча выпавший из пакета, — гость ведёт пользователей основы
умолчаниями вместо её цифр (тарифы, пробы шлюзов, переключение); ключ, молча
попавший в пакет, — настройка хоста основы (пути, порты, секреты) у второго
сервера; новый ключ без решения — то же самое при следующем выпуске.
"""
from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from awgbot.agent.reserve.package import conftable
from tests import priorkit

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

# Перечень пакета 4.2.0: (файл каталога, ключ; пусто — файл или раздел целиком).
FROZEN_420: frozenset[tuple[str, str]] = frozenset({
    *((f"{n}.yaml", "") for n in ("subscription", "grace", "limits", "pause", "quiet_hours", "notifications",
                                  "email", "resource_alerts")),
    *(("app.yaml", s) for s in ("client_config", "routing", "bonus", "timezone")),
    ("app.yaml", "awg.protocol_id"),
    *(("app.yaml", f"network.{k}") for k in ("server_host", "server_port", "subnet_prefix", "subnet_cidr",
                                             "ip_host_start", "ip_host_end")),
    ("reserve.yaml", "quorum"), ("reserve.yaml", "rf_block_minutes"),
    ("env", "BOT_TOKEN"), ("env", "ADMIN_ID"),
})
_ROUTING = ("enabled", "gw_interface", "client_subnet", "table", "fwmark", "lists_home_urls", "lists_refresh_hours",
            "user_domains_max", "denylist", "probe_targets", "probe_port", "probe_seconds", "probe_idle_multiplier",
            "failover", "link_ports", "link_cidrs", "gateways_max", "lan_space", "link_channel_port", "smb_tunnel")
# Замены против 4.2.0: прежний ключ → новые (пусто — снят); новый без прежнего — под ключом None.
REPLACED: dict[tuple[str, str] | None, tuple[tuple[str, str], ...]] = {
    # раздел маршрутизации делится по файлам каталога агента — едет ключами; пути (dnsmasq_*) не ехали и не едут
    ("app.yaml", "routing"): tuple(("app.yaml", f"routing.{k}") for k in _ROUTING),
    ("app.yaml", "bonus"): (),                   # не читается нигде
    ("env", "ADMIN_ID"): (),                     # администратор — участник реплики
    None: (("bot_identity.yaml", ""),),          # описание бота — в файл показа бота
}
# Ключи каталога, которые в пакет не едут, — поимённо.
NOT_SHIPPED: frozenset[tuple[str, str]] = frozenset({
    ("updates.yaml", ""), ("env", "ADMIN_ID"), ("app.yaml", "bonus"),
    *(("app.yaml", f"awg.{k}") for k in ("interface", "conf_dir", "migration_interface", "migration_subnet_prefix",
                                         "migration_dns")),
    *(("app.yaml", f"network.{k}") for k in ("ssh_port", "self_host")),
    *(("app.yaml", s) for s in ("firewall", "monitoring", "scheduler", "misfire_grace", "history",
                                "online_handshake_seconds", "missing_sweeps_threshold", "role", "guest", "gateway")),
    ("app.yaml", "routing.dnsmasq_conf"), ("app.yaml", "routing.dnsmasq_service"),
    *(("reserve.yaml", k) for k in (
        "ready", "return", "rf_via_mine", "pair_cidr", "pair_port", "pair_channel_port", "zone_cidr", "zone_rf_cidr",
        "zone_tg_cidr", "zone_pool", "rsv_cidrs", "suspect_seconds", "probe_seconds", "ask_seconds",
        "notify_online_minutes", "pkg_minutes", "min_interval_minutes", "healthy_seconds", "relay_idle_hours",
        "relay_max_days", "tg_pool_asns", "tg_pool_url", "tg_pool_hours", "tg_pool_max", "tg_pool_learn_syn",
        "tg_pool_stale_days")),
})
_KEYED = ("awg", "network", "routing")          # разделы app.yaml, которые едут или не едут ключами


def _shipped() -> set[tuple[str, str]]:
    return {(e[0], e[1]) for e in conftable.MAP}


def test_the_package_keys_are_those_of_4_2_0_with_the_named_replacements():
    want = set(FROZEN_420)
    for old, new in REPLACED.items():
        if old is not None:
            assert old in want, f"замена {old} — такого ключа в перечне 4.2.0 нет"
            want.discard(old)
        want |= set(new)
    got = _shipped()
    assert got == want, f"лишнее: {sorted(got - want)}; недостаёт: {sorted(want - got)}"


def _tag_bot_py() -> str:
    if not priorkit.have_tag():
        pytest.skip(f"нет тега {priorkit.TAG} в репозитории")
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"{priorkit.TAG}:awgbot/util/rsvpkg/bot.py"],
                       capture_output=True, text=True, timeout=30, check=True)
    return r.stdout


def test_the_frozen_list_is_what_the_code_of_the_tag_ships():
    src = _tag_bot_py()
    names = {}
    for node in ast.parse(src).body:
        target = node.target if isinstance(node, ast.AnnAssign) else (node.targets[0] if isinstance(node, ast.Assign)
                                                                       else None)
        if isinstance(target, ast.Name) and node.value is not None:
            try:
                names[target.id] = ast.literal_eval(node.value)
            except ValueError:
                pass
    tag = {(f"{n}.yaml", "") for n in names["CONF_FILES"]} | {("app.yaml", s) for s in names["APP_SECTIONS"]}
    tag |= {("app.yaml", f"{sec}.{k}") for sec, keys in names["APP_GUEST_KEYS"].items() for k in keys}
    tag |= {("env", k) for k in names["ENV_KEYS"]}
    assert 'return {"quorum": {**digits, "port": t.port}, "rf_block_minutes": rf}' in src, "цифры кворума тега — другие"
    tag |= {("reserve.yaml", "quorum"), ("reserve.yaml", "rf_block_minutes")}
    assert tag == set(FROZEN_420), f"перечень тега: {sorted(tag ^ set(FROZEN_420))}"


def _catalog() -> set[tuple[str, str]]:
    """Ключи каталога настроек: файлы `conf/` репозитория (`app.yaml` — по разделам, разделы
    `_KEYED` — по ключам; `reserve.yaml` — по ключам), ключи, которые читает код, и окружение."""
    out: set[tuple[str, str]] = {("env", "BOT_TOKEN"), ("env", "ADMIN_ID")}
    for path in sorted((ROOT / "conf").glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if path.name == "app.yaml":
            for sec, val in data.items():
                out |= ({("app.yaml", f"{sec}.{k}") for k in val} if sec in _KEYED and isinstance(val, dict)
                        else {("app.yaml", sec)})
        elif path.name == "reserve.yaml":
            out |= {("reserve.yaml", k) for k in data}
        else:
            out.add((path.name, ""))
    cfg = (ROOT / "awgbot" / "common" / "config.py").read_text(encoding="utf-8")
    out |= {("app.yaml", k) for k in re.findall(r'_app\.get\("([a-z_]+)"', cfg) if k not in _KEYED}
    for var, sec in (("_awg", "awg"), ("_net", "network"), ("_rt", "routing")):
        out |= {("app.yaml", f"{sec}.{k}") for k in re.findall(rf'\b{var}\.get\("([a-z_]+)"', cfg)}
    for p in sorted((ROOT / "awgbot").rglob("*.py")):
        for k in re.findall(r'"app\.routing\.([a-z_]+)', p.read_text(encoding="utf-8")):
            out.add(("app.yaml", f"routing.{k}"))
    return out


def test_every_key_of_the_settings_catalog_is_shipped_or_named_as_staying():
    shipped = _shipped()
    unknown = sorted(k for k in _catalog() if k not in shipped and k not in NOT_SHIPPED)
    assert not unknown, ("ключ настроек без решения — едет ли он резерву (строка conftable.MAP) "
                         f"или нет (NOT_SHIPPED): {unknown}")
    assert not shipped & NOT_SHIPPED, f"и едет, и не едет: {sorted(shipped & NOT_SHIPPED)}"


def test_the_catalog_reader_sees_the_keys_the_code_reads():
    """Сторож сторожа: ключи, которые код читает мимо conf/ репозитория, находятся."""
    cat = _catalog()
    assert {("app.yaml", "routing.client_subnet"), ("app.yaml", "routing.lan_space"), ("app.yaml", "role"),
            ("app.yaml", "awg.protocol_id"), ("reserve.yaml", "quorum"), ("updates.yaml", "")} <= cat


def test_each_entry_lands_in_the_catalog_of_its_part():
    """Части агента — файлы `agent/`, бота — `bot/`; приём одного ключа одним местом."""
    prefix = {conftable.AGENT: "agent/", conftable.GUEST: "agent/", conftable.BOT: "bot/"}
    for sfile, skey, part, tfile, tkey in conftable.MAP:
        assert tfile.startswith(prefix[part]), (sfile, skey, part, tfile)
    targets = [(e[2], e[3], e[4]) for e in conftable.MAP]
    sources = [(e[0], e[1]) for e in conftable.MAP]
    assert len(set(targets)) == len(targets) and len(set(sources)) == len(sources), "ключ дважды в таблице"
