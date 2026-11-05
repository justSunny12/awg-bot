"""
Эталоны провода (tests/wire): прежняя форма протоколов со шлюзами и
неизменная часть пары — байт в байт как у выпуска 4.2.0.

Шлюз 4.2.x и второй сервер 4.2.x обновляются позже сервера и читают ровно
эти строки. Сообщение, которое после переезда кода уходит хоть на байт иначе
(поле переименовано, порядок ключей, добивка, подпись), молча падает у них в
«неизвестное — игнорирую» или рвёт сессию — и шлюз остаётся без документа,
копии настроек, обновлений и голоса кворума, пока его не обновят руками.

Сборка — отдельным интерпретатором (tests/wire/build.py): код текущего дерева
и код тега v4.2.0 строят набор одной и той же функцией, и оба обязаны
совпасть с файлами. Совпадение с тегом — доказательство, что эталон снят с
выпуска, а не подогнан под то, что получилось сейчас.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WIRE = ROOT / "tests" / "wire"
BUILD = WIRE / "build.py"
TAG = "v4.2.0"
FILES = sorted(p.name for p in WIRE.glob("*.json"))

RULE = ("эталон прежней формы не меняется до снятия совместимости с 4.2.x: "
        "чини код, а не файл (tests/wire/README.md)")


def _env() -> dict:
    """Окружение сборщика: без путей и секретов хоста — их сборщик задаёт сам."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("AWG_BOT_") and k != "PYTHONPATH"}
    return env


def _build(tree: Path, cwd: Path) -> dict[str, str]:
    """Весь набор кодом дерева `tree`: {имя файла: текст эталона}."""
    proc = subprocess.run([sys.executable, str(BUILD), "--tree", str(tree)], capture_output=True, text=True,
                          cwd=str(cwd), env=_env(), timeout=300)
    assert proc.returncode == 0, (f"сборщик эталонов упал на дереве {tree} (rc={proc.returncode}):\n"
                                  + proc.stderr[-3000:])
    return json.loads(proc.stdout)


def _first_difference(want: str, got: str) -> str:
    """Первое расхождение построчно: номер строки и окрестность обеих сторон."""
    a, b = want.splitlines(), got.splitlines()
    for i in range(max(len(a), len(b))):
        x = a[i] if i < len(a) else "<конец файла>"
        y = b[i] if i < len(b) else "<конец файла>"
        if x != y:
            lo = max(0, i - 3)
            ctx = "\n".join(f"      {line[:160]}" for line in a[lo:i])
            return (f"строка {i + 1}:\n{ctx}\n  эталон: {x[:400]}\n  собрано: {y[:400]}")
    return "расхождение только в переводах строк"


def _mismatch(name: str, want: str, got: str | None, who: str) -> str:
    if got is None:
        return f"{name}: {who} такого файла не собирает — сообщение или группа пропали из набора. {RULE}"
    return f"tests/wire/{name}: {who} разошёлся с эталоном, {_first_difference(want, got)}\n{RULE}"


@pytest.fixture(scope="module")
def current(tmp_path_factory) -> dict[str, str]:
    return _build(ROOT, tmp_path_factory.mktemp("wire-cur"))


def _have_tag() -> bool:
    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "-q", "--verify", f"{TAG}^{{commit}}"],
                       capture_output=True, text=True)
    return r.returncode == 0


@pytest.fixture(scope="module")
def tagged(tmp_path_factory) -> dict[str, str]:
    """Набор кодом тега: распаковка тега (код, шаблоны conf, белый список
    конфигов) и сборка его интерпретатором — один раз на модуль."""
    if not _have_tag():
        pytest.skip(f"нет тега {TAG} в репозитории")
    base = tmp_path_factory.mktemp("wire-tag")
    tree = base / "tree"
    tree.mkdir()
    tar = subprocess.run(["git", "-C", str(ROOT), "archive", TAG, "awgbot", "conf", "install"],
                         capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(tree)], input=tar, check=True)
    return _build(tree, base)


def test_the_standards_are_in_place():
    """Сам набор на месте: без файлов сравнение ниже было бы зелёным даром."""
    assert {"kinds.json", "link-cfg.json", "link-server.json", "link-gateway.json", "link-snapshot.json",
            "join.json", "pair.json", "guest.json"} <= set(FILES), f"в tests/wire не хватает эталонов: {FILES}"


def test_the_current_tree_builds_exactly_the_set_of_standard_files(current):
    """Новая группа сообщений без эталона или пропавшая группа — видно сразу."""
    assert sorted(current) == FILES, (
        f"сборщик собирает {sorted(current)}, в tests/wire лежат {FILES}. {RULE}")


@pytest.mark.parametrize("name", FILES)
def test_the_current_tree_speaks_the_standard_byte_for_byte(current, name):
    want = (WIRE / name).read_text(encoding="utf-8")
    got = current.get(name)
    assert got == want, _mismatch(name, want, got, "код текущего дерева")


def test_the_v420_tag_builds_the_same_standards(tagged):
    """Эталоны сняты с выпуска 4.2.0: код тега собирает те же байты. Разошлось
    здесь и сошлось выше — эталон переписан под новый код, а шлюзы 4.2.x
    говорят по-старому."""
    bad = []
    for name in FILES:
        want = (WIRE / name).read_text(encoding="utf-8")
        got = tagged.get(name)
        if got != want:
            bad.append(_mismatch(name, want, got, f"код тега {TAG}"))
    extra = sorted(set(tagged) - set(FILES))
    if extra:
        bad.append(f"код тега {TAG} собирает файлы без эталона: {extra}")
    assert not bad, "\n\n".join(bad)


# ── набор покрывает прежнюю форму целиком ────────────────────────────────────
# Сборщик мог бы молча перестать строить сообщение (ветка ушла, подмена не
# сработала) — тогда эталон и сборка совпадут, а сторожить станет нечего.

def _load(name: str) -> dict:
    return json.loads((WIRE / name).read_text(encoding="utf-8"))


def test_the_cfg_standard_carries_every_section_and_every_ack_outcome():
    """Документ шлюзу 4.2.x — со всеми разделами, включая token; ответ — во
    всех исходах, включая висящий вопрос (wait) и временный отказ."""
    cfg = _load("link-cfg.json")
    doc = cfg["cfg"][0]["raw"]
    sections = _load("kinds.json")["cfg"]["sections"]
    assert sections == ["server", "env", "link", "mail", "token", "uplink", "reserve", "quorum"], sections
    assert [s for s in sections if s not in doc] == [], f"в документе нет разделов: {set(sections) - set(doc)}"
    assert doc["reserve"]["tg"] is True and cfg["cfg_without_rsvtg1"][0]["raw"]["reserve"]["tg"] is False, (
        "флаг tg раздела reserve (rsvtg1) должен быть в эталоне в обоих значениях")
    acks = [a["raw"] for a in cfg["cfg_ack"]]
    assert any(a["wait"] for a in acks), "нет ответа с висящим вопросом (wait)"
    assert any(a.get("retry") for a in acks), "нет временного отказа (retry)"
    assert any(a["declined"] for a in acks) and any(a["failed"] for a in acks) and any(a["applied"] for a in acks)
    assert any("*" in a["failed"] for a in acks), "нет отказа документа целиком"


def test_the_link_standards_name_every_prior_form_message():
    """Каждый вид прежней формы, который сервер 5.0.0 обязан говорить со шлюзом
    без новой возможности, — в эталоне хотя бы одним сообщением."""
    server = _load("link-server.json")
    gateway = _load("link-gateway.json")
    need_server = {"role", "keep_ok", "keep_none", "keep_back", "lists", "lists_ok", "lists_part", "peer_svc",
                   "own_set", "link_next", "link_go", "link_cancel", "upd", "upd_commit", "upd_revert",
                   "qask", "qtake", "qrel", "qneed", "qpause", "qstate", "ask"}
    need_gateway = {"hello", "keep", "svc", "peer_svc_ack", "lists_ack", "own_ev", "own_ack", "link_ack",
                    "link_done", "upd_ack", "qview"}
    assert need_server <= set(server), f"нет в эталоне сервера: {sorted(need_server - set(server))}"
    assert need_gateway <= set(gateway), f"нет в эталоне шлюза: {sorted(need_gateway - set(gateway))}"
    role = server["role"][0]["raw"]
    assert role["bot"] and "nonce" in role and role["caps"] == _load("kinds.json")["caps"]["server_role"], role
    hello = gateway["hello"][0]["raw"]
    assert hello["caps"] == _load("kinds.json")["caps"]["gateway_hello"] and "rsvtg1" in hello["caps"], hello
    assert {"keep_hash", "keep_new", "keep_fresh"} <= set(hello), "hello шлюза без полей копии настроек"
    whys = {m["raw"]["why"] for m in server["keep_back"]}
    assert whys == {"same", "device", "restore"}, whys


def test_the_snapshot_standard_carries_the_bot_of_the_gateway_and_only_known_fields():
    snap = _load("link-snapshot.json")["snap"][0]["raw"]
    fields = set(_load("kinds.json")["snapshot"]["fields"])
    assert snap["agent_bot"] == {"username": "awg_gw_one_bot", "name": "Шлюз один"}, snap.get("agent_bot")
    body = set(snap) - {"t", "seq", "ts"}
    assert body <= fields, f"в снимке поля вне закрытого списка: {sorted(body - fields)}"


def test_the_join_standard_has_the_pairing_hello_and_no_join_ok():
    """join_ok в следующем выпуске меняется — в эталон прежней формы он не идёт."""
    join = _load("join.json")
    assert set(join) == {"hello", "join_refused"}, sorted(join)
    hello = join["hello"][0]["raw"]
    assert {"join", "eph"} <= set(hello) and "keep1" not in hello["caps"], hello
    assert {m["raw"]["why"] for m in join["join_refused"]} >= {"gone", "code", "expired"}


def test_the_pair_standard_holds_only_the_stable_part():
    """Меняющиеся виды пары (идентичность, пакет, журнал) в эталон не попали —
    иначе их законная смена в следующем выпуске краснела бы как поломка."""
    pair = _load("pair.json")
    changing = {"st", "pair_ok", "pair_admin", "pkg", "jev", "jcnt"}
    assert not changing & set(pair["spec"]), sorted(changing & set(pair["spec"]))
    assert set(pair["spec"]["hello"]["fields"]) == {"nonce", "seen"}, pair["spec"]["hello"]
    assert {"ping", "slots", "qmem", "qkeys", "qview", "qstate", "qpause"} <= set(pair["spec"])
