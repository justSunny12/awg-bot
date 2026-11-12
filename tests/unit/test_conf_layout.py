"""Таблица раскладки настроек по каталогам частей (`common/conflayout`): полнота, сторож
«ключ без строки — провал», шаблоны каталогов частей и таблица пакета переезда как вид
этой же таблицы.

Цена ошибки: ключ, который читает код, а таблица не знает, — в раскладке по частям он
молча читается умолчанием и не пишется; ключ двумя строками — значение живёт в двух
файлах и расходится; шаблон части, разошедшийся с прежним, — установка новой раскладки
стартует не с теми значениями; вторая копия раскладки в таблице пакета — пакет и сам
каталог кладут ключ в разные файлы.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import yaml

from awgbot.agent.reserve.package import conftable
from awgbot.common import conflayout as L

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
CONF = ROOT / "conf"
_SETTINGS_CALLS = ("get", "get_int", "get_bool", "set_value", "on_change", "drop_keys")


def _leaves(d, prefix):
    if isinstance(d, dict) and d:
        for k, v in d.items():
            yield from _leaves(v, f"{prefix}.{k}")
    else:
        yield prefix


def _template_keys() -> set[str]:
    out: set[str] = set()
    for p in sorted(CONF.glob("*.yaml")):
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        out |= set(_leaves(data, p.stem))
    return out


def _config_keys() -> set[str]:
    """Ключи, которые фасад конфигурации читает из app.yaml, — и закомментированные в шаблоне."""
    src = (ROOT / "awgbot" / "common" / "config.py").read_text(encoding="utf-8")
    sections = (("_awg", "awg"), ("_net", "network"), ("_rt", "routing"), ("_gw", "gateway"),
                ("_cc", "client_config"), ("_sch", "scheduler"), ("_mis", "misfire_grace"), ("_hist", "history"))
    # раздел, который фасад берёт словарём и читает ключами, — по ключам
    out = {f"app.{k}" for k in re.findall(r'\b_app\.get\("([a-z_]+)"', src) if k not in dict(sections).values()}
    for var, sec in sections:
        out |= {f"app.{sec}.{k}" for k in re.findall(rf'\b{var}\.get\("([a-z_]+)"', src)}
    for var, stem in (("_updates", "updates"), ("_sub", "subscription"), ("_bi", "bot_identity")):
        out |= {f"{stem}.{k}" for k in re.findall(rf'\b{var}\.get\("([a-z_]+)"', src)}
    return out


def _settings_aliases(tree: ast.Module) -> set[str]:
    names = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "awgbot.common":
            names |= {a.asname or a.name for a in n.names if a.name == "settings"}
        elif isinstance(n, ast.Import):
            names |= {a.asname for a in n.names if a.name == "awgbot.common.settings" and a.asname}
    return names


def _code_keys() -> dict[str, str]:
    """Ключи настроек в коде: литералы «основа.путь» известных основ (и начала f-строк) и
    первые аргументы вызовов модуля настроек под любым его именем — ключ → где найден."""
    stems = "|".join(map(re.escape, L.stems()))
    literal = re.compile(rf"^(?:{stems})\.[a-z0-9_]+(?:\.[a-z0-9_]+)*\.?$")
    out: dict[str, str] = {}
    for p in sorted([*(ROOT / "awgbot").rglob("*.py"), *(ROOT / "tools").rglob("*.py")]):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        where = str(p.relative_to(ROOT))
        aliases = _settings_aliases(tree)
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and literal.match(n.value):
                if not n.value.endswith(".yaml"):
                    out.setdefault(n.value + "_" if n.value.endswith(".") else n.value, where)
            elif isinstance(n, ast.JoinedStr) and n.values and isinstance(n.values[0], ast.Constant):
                head = str(n.values[0].value)
                if literal.match(head) and head.endswith("."):
                    out.setdefault(head + "_", where)
            elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in _SETTINGS_CALLS
                  and isinstance(n.func.value, ast.Name) and n.func.value.id in aliases and n.args
                  and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)):
                out.setdefault(n.args[0].value, where)
    return out


def test_every_key_of_the_templates_and_of_config_finds_a_file():
    keys = _template_keys() | _config_keys()
    assert "app.routing.failover.window_samples" in keys and "app.gateway.unit" in keys, "условие теста"
    bad = {}
    for key in sorted(keys):
        try:
            L.locate(key)
        except KeyError as e:
            bad[key] = str(e)
    assert not bad, f"ключ без строки раскладки: {bad}"


def test_every_settings_key_the_code_reads_finds_a_file():
    keys = _code_keys()
    assert len(keys) > 150 and "app.routing.enabled" in keys and "email.imap_host" in keys, "сканер ослеп"
    bad = {}
    for key, where in sorted(keys.items()):
        try:
            L.locate(key)
        except KeyError:
            bad[key] = where
    assert not bad, f"ключ без строки раскладки (нужна строка в common/conflayout.ROWS): {bad}"


def test_a_key_without_a_row_is_refused():
    for key in ("app.no_such_section.x", "app.routing.no_such_key", "nofile.key", "app.routing", "app", "flat"):
        with pytest.raises(KeyError):
            L.locate(key)
    with pytest.raises(KeyError):
        L.place("env", "ADMIN_ID")                       # номер администратора не переезжает никуда
    with pytest.raises(KeyError):
        L.place("app.yaml", "")                          # прежний app.yaml делится между файлами


def test_rows_are_disjoint_and_land_in_the_catalogs_of_the_parts():
    for stem in L.stems():
        paths = [r[1] for r in L.ROWS if r[0] == stem]
        assert len(paths) == len(set(paths)), (stem, paths)
        for a in paths:
            for b in paths:
                assert a == b or not (a == "" or b.startswith(a + ".")), (stem, a, b)
        assert "" not in paths or len(paths) == 1, f"{stem}: файл целиком и ключи одновременно"
    for _s, _p, name, _k in L.ROWS:
        assert name.split("/")[0] in L.PARTS and name.endswith(".yaml"), name
    targets = [(r[2], r[3]) for r in L.ROWS]
    for i, (fa, ka) in enumerate(targets):
        for fb, kb in targets[i + 1:]:
            if fa == fb:
                assert ka and kb and ka != kb and not kb.startswith(ka + ".") and not ka.startswith(kb + "."), (
                    fa, ka, kb)


def test_located_key_keeps_its_path_under_the_row():
    assert L.locate("app.routing.failover.enabled") == ("agent/gateways.yaml", "routing.failover.enabled")
    assert L.locate("app.routing.enabled") == ("agent/routing.yaml", "routing.enabled")
    assert L.locate("app.role") == ("agent/network.yaml", "role")
    assert L.locate("app.timezone") == ("agent/schedule.yaml", "timezone")
    assert L.locate("limits.traffic_bonus_gb") == ("agent/limits.yaml", "traffic_bonus_gb")
    assert L.locate("email.imap_host") == ("agent/mail.yaml", "imap_host")
    assert L.locate("quiet_hours.quiet_hours_start") == ("bot/display.yaml", "quiet_hours.quiet_hours_start")
    assert L.place("env", "BOT_TOKEN") == ("bot/bot.env", "BOT_TOKEN")
    assert L.place("env", "GW_BOT_TOKEN_2") == ("agent/secrets.env", "GW_BOT_TOKEN_2")


def test_the_package_table_is_a_view_of_the_layout():
    for sfile, skey, _part, tfile, tkey in conftable.MAP:
        assert (tfile, tkey) == L.place(sfile, skey), (sfile, skey)
    src = (ROOT / "awgbot" / "agent" / "reserve" / "package" / "conftable.py").read_text(encoding="utf-8")
    lits = [n.value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    assert not [s for s in lits if s.startswith(("agent/", "bot/"))], "вторая копия раскладки в таблице пакета"


def _templates() -> dict[str, object]:
    return {str(p.relative_to(CONF)): yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            for d in L.PARTS for p in sorted((CONF / d).glob("*"))}


def test_the_templates_of_the_part_catalogs_are_the_prior_templates_split_by_the_table():
    tpl = _templates()
    assert set(tpl) == set(L.files()), f"шаблоны частей: {sorted(set(tpl) ^ set(L.files()))}"
    want: dict[str, dict] = {}
    for stem in L.stems():
        data = yaml.safe_load((CONF / f"{stem}.yaml").read_text(encoding="utf-8")) or {}
        placed, rest = L.split(stem, data)
        assert not rest, f"{stem}.yaml: ключи без строки раскладки {rest}"
        for name, part in placed.items():
            into = want.setdefault(name, {})
            for k, v in part.items():
                into[k] = {**into[k], **v} if isinstance(into.get(k), dict) else v
        assert L.assemble(stem, tpl) == data, f"{stem}: шаблоны частей дают не то, что прежний шаблон"
    for name in sorted(want):
        assert tpl[name] == want[name], name


def test_split_keeps_unknown_keys_apart_and_assemble_hides_them():
    app = {"role": "client", "bonus": {"x": 1}, "routing": {"enabled": True, "probe_port": 53, "foo": 1},
           "network": {"ssh_port": 22, "new_key": 5}}
    placed, rest = L.split("app", app)
    assert rest == {"bonus": {"x": 1}, "routing": {"foo": 1}}
    assert placed == {"agent/network.yaml": {"role": "client", "network": {"ssh_port": 22, "new_key": 5}},
                      "agent/routing.yaml": {"routing": {"enabled": True}},
                      "agent/gateways.yaml": {"routing": {"probe_port": 53}}}
    placed["agent/routing.yaml"]["stray"] = 1
    assert L.assemble("app", placed) == {k: v for k, v in app.items() if k != "bonus"} | {
        "routing": {"enabled": True, "probe_port": 53}}


def test_assemble_of_a_whole_file_that_is_missing_or_not_a_mapping_is_empty():
    assert L.assemble("limits", {}) == {}
    assert L.assemble("limits", {"agent/limits.yaml": ["x"]}) == {}
    assert L.assemble("quiet_hours", {"bot/display.yaml": {"quiet_hours": {"a": 1}}}) == {"a": 1}


def test_the_part_layout_is_recognised_only_next_to_a_conf_dir(tmp_path):
    (tmp_path / "agent").mkdir()
    assert L.parts_root(tmp_path / "conf") == tmp_path                  # прежнего каталога может уже не быть
    assert L.parts_root(tmp_path / "other") is None                     # временный каталог настроек — прежняя
    assert L.parts_root(tmp_path / "agent" / "conf") is None
    assert L.part_dirs(tmp_path) == (tmp_path / "agent",)               # шлюз без бота — каталога бота нет
    (tmp_path / "bot").mkdir()
    assert L.part_dirs(tmp_path) == (tmp_path / "agent", tmp_path / "bot")
