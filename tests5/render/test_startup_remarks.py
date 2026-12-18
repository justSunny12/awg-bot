"""Замечания при запуске словами: событие несёт код, место строки и данные JSON-строкой, шаблон
выбирает слова по коду (`render/remarks.WORDS`).

Цена ошибки: администратор видит словарь Python вместо замечания; новый код агента без слов молча
доходит заглушкой; текст ошибки системы с угловой скобкой ломает HTML-отправку и сообщение теряется
целиком; одно битое замечание роняет шаблон, и остальные не доходят вовсе.
"""
from __future__ import annotations

import ast
import json
import logging
from datetime import timedelta, timezone
from pathlib import Path

import pytest

from awgbot.proto import events as ev
from awgbot.render import events, remarks

TZ = timezone(timedelta(hours=3))
AGENT = Path(__file__).resolve().parents[2] / "awgbot" / "agent"

# данные каждого кода — по форме, которую выпускает его модуль
SAMPLES: dict[str, dict[str, object]] = {
    "parts_autostart": {"units": "awg-core, awg-agent", "states": "disabled, masked"},
    "no_link_conf": {"iface": "awglink"},
    "guard_unit_off": {},
    "no_client_subnet": {},
    "guard_failed": {},
    "guard_script_failed": {},
    "guard_not_started": {},
    "nftables_on": {},
    "no_server_host": {},
    "autostart_off": {"iface": "awg0", "state": "disabled"},
    "silent": {"iface": "awg0"},
    "conf_unreadable": {"iface": "awg0", "why": "read", "path": "/srv/awg-confs/awg0.conf", "detail": "EACCES"},
    "filter_off": {},
    "open_unresolved": {},
    "open_empty": {},
    "unresolved": {"names": "a.example.org, b.example.org"},
    "no_listen_port": {},
    "rival_ufw": {},
    "rival_firewalld": {},
    "users_silent": {"addrs": "192.0.2.1, 192.0.2.2", "hint": "no_answer"},
    "bind_failed": {"why": "taken", "addrs": "192.0.2.1", "proc": "named"},
    "disk_low": {"free_mb": 120, "need_mb": 500},
    "routing_down": {"layer": "no_route", "net": "198.51.100.0/24"},
    "all_down": {"names": "gw1\ngw2"},
    "active_down": {"slot": 2, "name": "gw2", "verdict": "down"},
    "standby_down": {"slot": 3, "name": "gw3", "active": "gw2"},
    "mail_resume_broken": {"check": "login", "said": ""},
}


def _remark(code: str, rank: int, data: object) -> dict[str, object]:
    raw = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, sort_keys=True)
    return {"code": code, "rank": rank, "data": raw}


def _render(*items: dict[str, object]) -> str:
    tmpl = events.find(ev.evt_health_startup_remarks, "", "admin")
    assert tmpl is not None
    return tmpl.marked({"remarks": list(items)}, TZ)


def _lines(text: str) -> list[str]:
    return [line[2:] for line in text.split("\n") if line.startswith("• ")]


def _stub(code: str) -> str:
    return remarks.STUB.format(code=code)


# ── коды агента: опись по исходникам ─────────────────────────────────────────

def _codes_of(text: str, rel: str) -> set[str]:
    """Коды вызовов `Remark(...)` (и `<модуль>.Remark(...)`) файла. Код обязан читаться без исполнения: строкой,
    строковой константой модуля или переменной, чьё место берётся из таблицы `RANKS` модуля
    (`Remark(code, RANKS[code], …)` — тогда коды — ключи таблицы). Иное — красное на этот вызов: такой код
    сторож не видит, и новый код ушёл бы заглушкой."""
    tree = ast.parse(text)
    consts: dict[str, str] = {}
    ranks: list[str] = []
    for node in tree.body:
        target = value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        if not isinstance(target, ast.Name) or value is None:
            continue
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            consts[target.id] = value.value
        if target.id == "RANKS" and isinstance(value, ast.Dict):
            ranks = [k.value for k in value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
    codes: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not ((isinstance(func, ast.Name) and func.id == "Remark")
                or (isinstance(func, ast.Attribute) and func.attr == "Remark")):
            continue
        arg = node.args[0] if node.args else None
        rank = node.args[1] if len(node.args) > 1 else None
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            codes.add(arg.value)
        elif isinstance(arg, ast.Name) and arg.id in consts:
            codes.add(consts[arg.id])
        elif (isinstance(arg, ast.Name) and ranks and isinstance(rank, ast.Subscript)
              and isinstance(rank.value, ast.Name) and rank.value.id == "RANKS"
              and isinstance(rank.slice, ast.Name) and rank.slice.id == arg.id):
            codes.update(ranks)
        else:
            raise AssertionError(f"{rel}:{node.lineno}: код замечания не читается — строкой, константой модуля "
                                 "или ключом его RANKS")
    return codes


def _agent_codes(root: Path = AGENT) -> dict[str, list[str]]:
    """Код → модули, которые его выпускают."""
    found: dict[str, list[str]] = {}
    for path in sorted(root.rglob("*.py")):
        rel = str(path.relative_to(root))
        for code in _codes_of(path.read_text(encoding="utf-8"), rel):
            found.setdefault(code, []).append(rel)
    return found


def test_every_agent_code_has_words_and_every_word_has_a_code():
    codes = set(_agent_codes())
    assert codes, "опись кодов пуста"
    assert codes - set(remarks.WORDS) == set(), "код агента без слов"
    assert set(remarks.WORDS) - codes == set(), "слова без кода у агента"


def test_the_guard_sees_an_attribute_call_and_refuses_an_unreadable_code(tmp_path):
    (tmp_path / "attr.py").write_text('from x import wiring\nwiring.Remark("zz_attr", 1)\n', encoding="utf-8")
    assert _agent_codes(tmp_path) == {"zz_attr": ["attr.py"]}
    (tmp_path / "mixed.py").write_text('OTHER = "silent"\nx = 1\nRemark("silent", 1)\n'
                                       'Remark(OTHER if x else "zz_new", 2)\n', encoding="utf-8")
    with pytest.raises(AssertionError, match="mixed.py:4"):
        _agent_codes(tmp_path)
    (tmp_path / "mixed.py").write_text('RANKS = {"a": 1}\nfor code in RANKS:\n    Remark(code, 3)\n', encoding="utf-8")
    with pytest.raises(AssertionError, match="mixed.py:3"):
        _agent_codes(tmp_path)


def test_codes_do_not_repeat_across_modules():
    """Модуля в событии нет: один код у двух модулей — одни слова на два разных смысла."""
    twice = {code: where for code, where in _agent_codes().items() if len(where) > 1}
    assert twice == {}


def test_samples_cover_the_table():
    assert set(SAMPLES) == set(remarks.WORDS)


# ── слова ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("code", sorted(SAMPLES))
def test_every_code_is_drawn_in_words_with_its_data(code):
    text = _render(_remark(code, 10, SAMPLES[code]))
    (line,) = _lines(text)
    assert line
    assert "{" not in line and "'code'" not in line and "rank" not in line
    assert _stub(code) not in line
    for value in SAMPLES[code].values():
        if (isinstance(value, int) or code in ("unresolved", "all_down", "parts_autostart", "no_link_conf")
                or str(value).startswith(("gw", "/"))):
            for part in str(value).replace("\n", ", ").split(", "):
                assert part in line, f"{code}: данные {part!r} не в словах"


def test_data_is_escaped_and_ticks_become_monospace():
    line = _lines(_render(_remark("conf_unreadable", 130, {"iface": "awg0", "why": "<b>DUMMY</b>"})))[0]
    assert "<b>" not in line and "&lt;b&gt;DUMMY" in line
    (host,) = _lines(_render(_remark("no_server_host", 5, {})))
    assert "`" not in host and "<code>" in host


def test_mail_says_the_server_reply_and_escapes_it():
    (line,) = _lines(_render(_remark("mail_resume_broken", 1000, {"check": "login", "said": "535 <auth> DUMMY"})))
    assert "535 &lt;auth&gt; DUMMY" in line


def test_carrier_links_its_card_and_names_are_escaped():
    (active,) = _lines(_render(_remark("active_down", 150, {"slot": 4, "name": "<b>DUMMY", "verdict": "down"})))
    assert 'data-ref="slot:4"' in active and "&lt;b&gt;DUMMY" in active and "<b>DUMMY" not in active
    standby = _lines(_render(_remark("standby_down", 160, {"slot": 5, "name": "<i>A", "active": "<i>B"})))[0]
    assert "&lt;i&gt;A" in standby and "&lt;i&gt;B" in standby and "<i>" not in standby
    assert _lines(_render(_remark("all_down", 145, {"names": "<s>A\nB"})))[0].count("&lt;s&gt;A") == 1


def test_carrier_without_a_way_out_is_not_called_silent():
    down = _lines(_render(_remark("active_down", 150, {"slot": 1, "name": "gw1", "verdict": "down"})))[0]
    path = _lines(_render(_remark("active_down", 150, {"slot": 1, "name": "gw1", "verdict": "path"})))[0]
    assert down != path


def test_nameless_gateway_and_no_carrier_still_read():
    (nameless,) = _lines(_render(_remark("standby_down", 160, {"slot": 6, "name": "", "active": ""})))
    assert "6" in nameless and _stub("standby_down") not in nameless
    assert nameless == nameless.rstrip(), "без несущего фраза оборвана на пустом имени"
    (ok,) = _lines(_render(_remark("active_down", 150, {"slot": 1, "name": "gw1", "verdict": "ok"})))
    assert ok == remarks.remark_words({"code": "active_down", "data": "{}"})
    assert ok.endswith(_stub("active_down"))


def test_all_down_names_every_gateway_in_one_item():
    text = _render(_remark("all_down", 145, {"names": "gw1\ngw2\ngw3"}))
    (line,) = _lines(text)
    assert all(n in line for n in ("gw1", "gw2", "gw3"))


def test_routing_layer_without_net_and_unknown_layer_still_speak():
    (no_net,) = _lines(_render(_remark("routing_down", 140, {"layer": "no_link"})))
    (odd,) = _lines(_render(_remark("routing_down", 140, {"layer": "new_layer"})))
    assert _stub("routing_down") not in no_net
    assert "<code>new_layer</code>" in odd and _stub("routing_down") not in odd


@pytest.mark.parametrize("layer", ["{0}", "{}", "{net.real}", "{net}"])
def test_an_unknown_layer_is_data_not_a_format_string(layer):
    good = _remark("silent", 120, SAMPLES["silent"])
    got = _lines(_render(good, _remark("routing_down", 140, {"layer": layer, "net": "198.51.100.0/24"}), good))
    assert len(got) == 3 and got[0] == got[2]
    assert f"<code>{layer}</code>" in got[1], "слой подставлен как строка формата"


def test_users_silent_says_why_the_resolver_is_silent():
    addrs = "192.0.2.1"
    lines = {hint: _lines(_render(_remark("users_silent", 100, {"addrs": addrs, "hint": hint})))[0]
             for hint in ("unit_inactive", "no_answer", "")}
    assert len(set(lines.values())) == 3, "подсказка молчания резолвера не показана"
    assert all(addrs in line and _stub("users_silent") not in line for line in lines.values())


@pytest.mark.parametrize("why", ["taken", "system_dnsmasq", "host_dns", "unit_inactive", "not_bound"])
def test_bind_failed_has_words_for_every_reason(why):
    (line,) = _lines(_render(_remark("bind_failed", 101, {"why": why, "addrs": "192.0.2.7", "proc": ""})))
    assert "192.0.2.7" in line and _stub("bind_failed") not in line


def test_conf_reason_is_in_words_and_the_path_is_the_one_named():
    """`why` — `absent` (файла нет) или код службы хоста (`read`); путь — из данных: каталог конфигов —
    настройка хоста, а при отсутствии файла служба хоста пути не называет."""
    (absent,) = _lines(_render(_remark("conf_unreadable", 130, {"iface": "awg0", "why": "absent"})))
    (read,) = _lines(_render(_remark("conf_unreadable", 130, SAMPLES["conf_unreadable"])))
    (odd,) = _lines(_render(_remark("conf_unreadable", 130, {"iface": "awg0", "why": "write"})))
    assert "absent" not in absent and "awg0" in absent and ".conf" not in absent
    assert "(read)" not in read and "/srv/awg-confs/awg0.conf" in read
    assert absent != odd and "write" in odd
    assert "EACCES" in read
    (marked,) = _lines(_render(_remark("conf_unreadable", 130, {"iface": "awg0", "why": "read", "detail": "<i>E"})))
    assert "&lt;i&gt;E" in marked and "<i>" not in marked


def test_parts_name_every_unit_with_its_state_and_one_command():
    (two,) = _lines(_render(_remark("parts_autostart", 2, SAMPLES["parts_autostart"])))
    assert "<code>awg-core</code> (disabled)" in two and "<code>awg-agent</code> (masked)" in two
    assert "<code>systemctl enable awg-core awg-agent</code>" in two
    (one,) = _lines(_render(_remark("parts_autostart", 2, {"units": "awg-bot", "states": "disabled"})))
    assert "<code>systemctl enable awg-bot</code>" in one and one != two


@pytest.mark.parametrize("data", [{"units": "awg-core, awg-agent", "states": "disabled"},
                                  {"units": "", "states": ""}], ids=["unpaired", "empty"])
def test_parts_out_of_pair_are_a_stub(data):
    (line,) = _lines(_render(_remark("parts_autostart", 2, data)))
    assert line == remarks.remark_words({"code": "parts_autostart", "data": "{}"})
    assert line.endswith(_stub("parts_autostart"))


def test_link_conf_names_the_file_of_the_link_interface_monospaced():
    (line,) = _lines(_render(_remark("no_link_conf", 30, {"iface": "awglnk7"})))
    assert "<code>awglnk7.conf</code>" in line


def test_gateway_guard_lines_differ_by_cause():
    codes = ("guard_failed", "guard_not_started", "guard_script_failed")
    lines = {c: _lines(_render(_remark(c, 60, {})))[0] for c in codes}
    assert len(set(lines.values())) == 3


def test_nftables_command_is_monospace_and_the_line_has_no_final_period():
    (line,) = _lines(_render(_remark("nftables_on", 90, {})))
    assert "<code>systemctl disable nftables</code>" in line and not line.endswith(".")


# ── порядок и сбои ───────────────────────────────────────────────────────────

def test_lines_keep_the_event_order():
    items = [_remark("autostart_off", 10, SAMPLES["autostart_off"]),
             _remark("disk_low", 110, SAMPLES["disk_low"]),
             _remark("routing_down", 140, SAMPLES["routing_down"])]
    alone = [_lines(_render(item))[0] for item in items]
    assert _lines(_render(*items)) == alone


@pytest.mark.parametrize("bad", [
    _remark("no_such_code", 7, {}),
    _remark("disk_low", 110, "{не json"),
    _remark("disk_low", 110, "[1, 2]"),
    _remark("disk_low", 110, {"free_mb": "много"}),
    _remark("silent", 120, {}),
], ids=["unknown", "broken_json", "not_object", "wrong_type", "missing_key"])
def test_bad_remark_becomes_a_stub_and_the_rest_arrive(bad, caplog):
    good = _remark("silent", 120, SAMPLES["silent"])
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="awgbot.render"):
        got = _lines(_render(good, bad, good))
    assert len(got) == 3
    assert got[0] == got[2] == _lines(_render(good))[0]
    assert got[1] == _stub(str(bad["code"]))
    assert len([r for r in caplog.records if r.name == "awgbot.render"]) == 1


def test_remark_not_a_record_is_a_stub():
    assert remarks.remark_words("DUMMY") == _stub("?")
