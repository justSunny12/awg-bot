"""Сторож проверок стенда пары по событиям очереди (tests/lab/evlab.sh): что и кому сказано,
сценарии проверяют по имени события каталога и его полям — по строке доставки в журнале узла и
по строке очереди в его базе, а не по словам сообщения в макете Bot API.

Что держит:
- помощников по словам (`tg_count`, `rt_tg`, `loud`) в стенде нет; в вызовах помощников событий
  нет кириллицы — только имена, поля и выражения над ними; каждое названное имя есть в каталоге
  (вид, а если назван вариант — и вариант);
- журнал макета Bot API сценарий читает только там, где проверяет ответ нажавшему (не событие), —
  со строкой «ответ нажавшему» рядом;
- узел стенда несёт интерфейс очереди событий так же, как сборка сервера: почтальон, подписчик с
  адресами ссылок, повод выпуска и такт эскалации;
- сам помощник считает по подложенному журналу и базе то, что должен.

Цена ошибки: проверка по словам падает от правки вычитки, а не от дефекта (прогон стенда впустую
и ложная находка); событие, ушедшее сводкой после простоя, по словам не находится вовсе, хотя
доставлено; опечатка в имени события — сценарий «ждёт» событие, которого нет, и проверяет ноль
вместо одного; узел без такта эскалации или почтальона молчит там, где сервер пишет письмо.
"""
from __future__ import annotations

import ast
import json
import re
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LAB = ROOT / "tests" / "lab"
SCRIPTS = sorted([*LAB.glob("*.sh"), *(LAB / "scenarios").glob("*.sh")])
CYR = re.compile(r"[А-Яа-яЁё]")
CALL = re.compile(r"\b(ev_count|ev_issued|ev_row|ev_fields|ev_wait|rt_said)\s")
NAME = re.compile(r"\bevt_[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?\*?")


def _segment(rest: str) -> str:
    """Отрезок вызова: до закрывающей скобки подстановки `$(…)`, в которой он стоит, до `||` или конца строки
    (скобки внутри одинарных кавычек — выражение над строкой очереди — не в счёт)."""
    depth, quoted = 0, False
    for i, ch in enumerate(rest):
        if ch == "'":
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
            if depth < 0:
                return rest[:i]
        elif not quoted and rest.startswith("||", i):
            return rest[:i]
    return rest


def _calls() -> list[tuple[str, int, str]]:
    """(файл, строка, отрезок вызова помощника событий) по всем скриптам стенда, кроме самого помощника."""
    out = []
    for path in SCRIPTS:
        if path.name == "evlab.sh":
            continue
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            for m in CALL.finditer(line):
                out.append((path.name, no, _segment(line[m.start():])))
    return out


def test_no_text_helpers_left_in_the_lab():
    found = [f"{p.relative_to(ROOT)}:{no}: {line.strip()}" for p in SCRIPTS
             for no, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
             if re.search(r"\b(tg_count|rt_tg|loud)\b", line)]
    assert not found, "проверки стенда по словам сообщений (снять, проверять событием):\n" + "\n".join(found)


def test_event_checks_have_no_cyrillic():
    calls = _calls()
    assert len(calls) >= 30, f"проверок событий в сценариях подозрительно мало: {len(calls)}"
    bad = [f"{f}:{no}: {seg}" for f, no, seg in calls if CYR.search(seg)]
    assert not bad, "в проверках событий — слова, а не имена и поля:\n" + "\n".join(bad)


def test_every_named_event_is_in_the_catalog():
    cat = tomllib.loads((ROOT / "awgbot" / "proto" / "events.toml").read_text(encoding="utf-8"))
    bad = []
    for f, no, seg in _calls():
        for name in NAME.findall(seg):
            if name.endswith("*"):
                if not any(k.startswith(name[:-1]) for k in cat):
                    bad.append(f"{f}:{no}: {name} — ни одного вида с таким началом")
                continue
            kind, _, variant = name.partition(".")
            rec = cat.get(kind)
            if rec is None:
                bad.append(f"{f}:{no}: {kind} — вида нет в каталоге")
            elif variant and variant not in (rec.get("variants") or []):
                bad.append(f"{f}:{no}: {name} — у вида нет варианта {variant}")
    assert not bad, "\n".join(bad)


def test_bot_api_journal_is_read_only_for_answers_to_the_presser():
    """Сообщения в журнале макета (`sendMessage`) сценарий разбирает только ради ответа нажавшему: пометка — в
    той же строке или в 12 строках выше (вставка Python целиком). Опрос (`getUpdates`) и вебхук — не сообщения."""
    bad = []
    for path in sorted((LAB / "scenarios").glob("*.sh")):
        lines = path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if "sendMessage" not in line or line.lstrip().startswith("#"):
                continue
            if not any("ответ нажавшему" in x for x in lines[max(0, i - 12):i + 1]):
                bad.append(f"{path.name}:{i + 1}: {line.strip()}")
    assert not bad, ("журнал макета Bot API читается не ради ответа нажавшему — сказанное событием проверяется "
                     "evlab.sh:\n" + "\n".join(bad))


# ── узел стенда несёт интерфейс очереди, как сборка сервера ──────────────────

def _called(fn: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            names.add(f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", ""))
            if getattr(f, "id", getattr(f, "attr", "")) in ("Adapter", "EventsAdapter", "_EventsAdapter"):
                names.update(f"Adapter.{k.arg}" for k in node.keywords)
    return names


def _func(path: Path, name: str) -> ast.AST:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef | ast.FunctionDef) and n.name == name)


def test_pair_node_wires_the_event_queue_like_the_server_build():
    want = {"mail_by", "on_emitted", "Adapter.href", "Adapter.tz"}
    server = _called(_func(ROOT / "awgbot" / "runtime" / "main" / "client.py", "main"))
    assert want <= server, f"сборка сервера сменила проводку очереди событий — сторож устарел: {sorted(want - server)}"
    sched = (ROOT / "awgbot" / "runtime" / "scheduler" / "client.py").read_text(encoding="utf-8")
    assert "add_events_escalate(scheduler, services)" in sched, "такт эскалации ушёл из планировщика сервера"
    node = _called(_func(LAB / "pairnode.py", "run"))
    missing = sorted((want | {"add_events_escalate"}) - node)
    assert not missing, f"узел стенда пары без части интерфейса очереди сервера: {missing}"


# ── самопроверка помощника на подложенных журнале и базе ─────────────────────

def _plant(tmp_path: Path) -> Path:
    from awgbot.agent.kernel import tables
    pl = tmp_path / "pair"
    (pl / "A" / "data").mkdir(parents=True)
    (pl / "A" / "node.log").write_text("\n".join([
        "2026-11-13 10:00:00,100 awgbot.events событие evt_reserveQuorum_tie.leader → admin (поля: me, peer)",
        "2026-11-13 10:00:01,200 awgbot.events evt_reserveQuorum_tie.leader → admin: доставлено (telegram)",
        "2026-11-13 10:00:02,000 awgbot.events evt_reserveQuorum_tie.candidate → peer_admin: доставлено (telegram)",
        "2026-11-13T10:05:00+05:00 INFO awgbot.events evt_reserveQuorum_tie_over.moved → admin: доставлено (telegram)",
        "Traceback: evt_reserveQuorum_tie.leader → admin: доставлено (telegram)",
        "2026-11-13 10:06:00,000 awgbot.events evt_regionalRouting_restored.gateway_up → admin: адресату не доставить (telegram)",
    ]) + "\n", encoding="utf-8")
    con = sqlite3.connect(pl / "A" / "data" / "bot.db")
    con.execute(tables.EV_OUTBOX)
    for at, kind, variant, urg, fields, state in (
            ("2026-11-13T10:00:00+03:00", "evt_reserveSwitch_rf_transit_lost", "", "normal", {"reason": "off"}, "acked"),
            ("2026-11-13T10:10:00+03:00", "evt_reserveSwitch_rf_transit_lost", "", "normal", {"reason": "link"}, "new"),
            ("2026-11-13T10:10:00+03:00", "evt_reserveQuorum_tie", "candidate", "critical", {"peer_told": False}, "acked")):
        con.execute("INSERT INTO ev_outbox (eid, at, kind, variant, role, urgency, fields, state) VALUES (0, ?, ?, ?, 'admin', ?, ?, ?)",
                    (at, kind, variant, urg, json.dumps(fields), state))
    con.commit()
    con.close()
    return pl


def _ev(pl: Path, *args: str) -> str:
    script = '. "$1"; shift; "$@"'
    env = {"PL": str(pl), "PY": sys.executable, "PATH": "/usr/bin:/bin", "TZ": "Asia/Yekaterinburg"}
    res = subprocess.run(["bash", "-c", script, "ev", str(LAB / "evlab.sh"), *args],
                         capture_output=True, text=True, timeout=30, env=env)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def test_evlab_counts_deliveries_and_issues_by_name_variant_role_and_moment(tmp_path):
    pl = _plant(tmp_path)
    assert _ev(pl, "ev_count", "A", "evt_reserveQuorum_tie") == "2"                       # любой вариант, любая роль
    assert _ev(pl, "ev_count", "A", "evt_reserveQuorum_tie", "0", "admin") == "1"
    assert _ev(pl, "ev_count", "A", "evt_reserveQuorum_tie.candidate") == "1"
    assert _ev(pl, "ev_count", "A", "evt_reserveQuorum_tie_over") == "1"                  # строка с поясом
    assert _ev(pl, "ev_count", "A", "evt_reserveQuorum_*") == "3"
    assert _ev(pl, "ev_count", "A", "evt_regionalRouting_*") == "0"                       # не доставлено — не в счёт
    assert _ev(pl, "ev_issued", "A", "evt_reserveQuorum_tie.leader") == "1"
    # момент: 10:00:01 местного (пояс +05:00) — строка в 10:00:00 уже раньше
    t = subprocess.run([sys.executable, "-c", "import datetime;print(int(datetime.datetime.fromisoformat("
                        "'2026-11-13T10:00:01+05:00').timestamp()))"], capture_output=True, text=True).stdout.strip()
    assert _ev(pl, "ev_issued", "A", "evt_reserveQuorum_tie.leader", t) == "0"
    assert _ev(pl, "ev_count", "A", "evt_reserveQuorum_tie", t) == "2"
    assert _ev(pl, "ev_wait", "A", "evt_reserveQuorum_tie_over", "1") == ""


def test_evlab_rows_filter_by_expression_and_moment(tmp_path):
    pl = _plant(tmp_path)
    assert _ev(pl, "ev_row", "A", "evt_reserveSwitch_rf_transit_lost", "True") == "2"
    assert _ev(pl, "ev_row", "A", "evt_reserveSwitch_rf_transit_lost", 'f["reason"] == "off" and r["state"] == "acked"') == "1"
    since = subprocess.run([sys.executable, "-c", "import datetime;print(int(datetime.datetime.fromisoformat("
                            "'2026-11-13T10:05:00+03:00').timestamp()))"], capture_output=True, text=True).stdout.strip()
    assert _ev(pl, "ev_row", "A", "evt_reserveSwitch_rf_transit_lost", since, 'r["urgency"] != "silent"') == "1"
    assert _ev(pl, "ev_row", "A", "evt_reserveQuorum_tie.candidate", 'f["peer_told"] is False') == "1"
    last = json.loads(_ev(pl, "ev_fields", "A", "evt_reserveSwitch_rf_transit_lost"))
    assert last["fields"] == {"reason": "link"} and last["state"] == "new", last
