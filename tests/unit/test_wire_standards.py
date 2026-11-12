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

import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests import priorkit

ROOT = Path(__file__).resolve().parents[2]
WIRE = ROOT / "tests" / "wire"
BUILD = WIRE / "build.py"
TAG = priorkit.TAG
DEVIATIONS_FILE = WIRE / "deviations.json"
CURRENT_ONLY_FILE = WIRE / "current-only.json"            # эталоны только текущего дерева — тег их не строит
FILES = sorted(p.name for p in WIRE.glob("*.json") if p not in (DEVIATIONS_FILE, CURRENT_ONLY_FILE))

RULE = ("эталон прежней формы не меняется до снятия совместимости с 4.2.x: "
        "чини код, а не файл (tests/wire/README.md)")


def _env() -> dict:
    """Окружение сборщика: без путей и секретов хоста — их сборщик задаёт сам."""
    return priorkit.clean_env()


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


@pytest.fixture(scope="module")
def tag_tree(tmp_path_factory) -> Path:
    """Распакованный тег: код, шаблоны conf, белый список конфигов — один раз на модуль."""
    if not priorkit.have_tag():
        pytest.skip(f"нет тега {TAG} в репозитории")
    return priorkit.unpack_tag(tmp_path_factory.mktemp("wire-tag"))


@pytest.fixture(scope="module")
def tagged(tag_tree) -> dict[str, str]:
    """Набор кодом тега его интерпретатором."""
    return _build(tag_tree, tag_tree.parent)


def _deviations() -> list[dict]:
    return json.loads(DEVIATIONS_FILE.read_text(encoding="utf-8"))


def _current_only() -> dict[str, dict]:
    return {d["file"]: d for d in json.loads(CURRENT_ONLY_FILE.read_text(encoding="utf-8"))}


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


def test_every_deviation_entry_is_complete_and_points_at_a_real_message():
    """Запись перечня — сообщение эталона с причиной и выпуском; ссылка в никуда
    молча разрешила бы расхождение где-то ещё."""
    seen = set()
    for d in _deviations():
        assert {"file", "kind", "index", "what", "readable", "since"} <= set(d) and all(
            str(d[k]).strip() for k in ("what", "readable", "since")), f"запись перечня неполная: {d}"
        key = (d["file"], d["kind"], int(d["index"]))
        assert key not in seen, f"запись перечня повторяется: {key}"
        seen.add(key)
        assert d["file"] in FILES, f"перечень ссылается на неизвестный эталон: {d['file']}"
        rows = json.loads((WIRE / d["file"]).read_text(encoding="utf-8")).get(d["kind"]) or []
        assert 0 <= int(d["index"]) < len(rows), f"в {d['file']} нет сообщения {d['kind']}[{d['index']}]"


def test_every_current_only_entry_is_complete_and_names_a_standard_file():
    """Запись перечня «только текущим деревом» — файл эталона с причиной и выпуском;
    отступления внутри такого файла не бывает — сверять с тегом нечего."""
    only = _current_only()
    for name, d in only.items():
        assert {"file", "what", "why", "since"} <= set(d) and all(
            str(d[k]).strip() for k in ("what", "why", "since")), f"запись перечня неполная: {d}"
        assert name in FILES, f"перечень ссылается на неизвестный эталон: {name}"
    assert not {d["file"] for d in _deviations()} & set(only), "отступление в файле, которого тег не строит"


def test_the_v420_tag_builds_the_same_standards_except_the_listed_deviations(tagged):
    """Эталоны сняты с выпуска 4.2.0: код тега собирает те же байты везде, кроме
    сознательных отступлений из tests/wire/deviations.json. У отступления тело
    (raw) обязано совпасть — различаться вправе только строка провода; у
    отступления с пометкой `body` различается само тело (новое поле или значение,
    которое прежняя сторона читает, — это проверяет следующий тест). Запись, за
    которой нет различия, — провал: перечень не копит устаревшее."""
    bad = []
    by_file: dict[str, list[dict]] = {}
    for d in _deviations():
        by_file.setdefault(d["file"], []).append(d)
    only = _current_only()
    for name in FILES:
        want = (WIRE / name).read_text(encoding="utf-8")
        got = tagged.get(name)
        if name in only:
            if got is not None:
                bad.append(f"{name}: код тега {TAG} его строит — убери запись из tests/wire/current-only.json")
            continue
        if got is not None and name in by_file:
            ours, theirs = json.loads(want), json.loads(got)
            for d in by_file[name]:
                kind, i = d["kind"], int(d["index"])
                try:
                    old = theirs[kind][i]
                except (KeyError, IndexError):
                    bad.append(f"{name}: код тега {TAG} не собирает {kind}[{i}] из перечня отступлений")
                    continue
                new = ours[kind][i]
                if d.get("body"):
                    if old["raw"] == new["raw"]:
                        bad.append(f"{name}: {kind}[{i}] помечено отступлением тела, но тело совпадает с {TAG} — "
                                   "убери пометку или запись")
                elif old["raw"] != new["raw"]:
                    bad.append(f"{name}: {kind}[{i}] — тело (raw) разошлось с {TAG}; перечень разрешает только "
                               f"строку провода, форма тела не отступление.\n  {TAG}: {old['raw']}\n"
                               f"  эталон: {new['raw']}")
                elif old["line"] == new["line"]:
                    bad.append(f"{name}: {kind}[{i}] в перечне отступлений, но строка провода совпадает с "
                               f"{TAG} — убери запись из tests/wire/deviations.json")
                theirs[kind][i] = new                     # остальное в файле — байт в байт, как без перечня
            got = json.dumps(theirs, sort_keys=True, ensure_ascii=False, indent=1) + "\n"
        if got != want:
            bad.append(_mismatch(name, want, got, f"код тега {TAG}"))
    extra = sorted(set(tagged) - set(FILES))
    if extra:
        bad.append(f"код тега {TAG} собирает файлы без эталона: {extra}")
    assert not bad, "\n\n".join(bad)


_TAG_UNPACK = """
import base64, json, sys
sys.path.insert(0, sys.argv[1])
import awgbot.util.gwlink as gwlink
assert gwlink.__file__.startswith(sys.argv[1]), gwlink.__file__
req = json.loads(sys.stdin.read())
key = gwlink.channel_key(req["priv"])
out = [gwlink.unpack(key, line, nonce=base64.b64decode(nonce)) for line, nonce in req["lines"]]
print(json.dumps(out, ensure_ascii=False))
"""


def test_the_previous_release_reads_every_deviation_into_the_same_body(tag_tree):
    """«4.2.x это читает» — проверкой, а не словом: строку отступления из эталона
    разбирает gwlink кода тега тем же ключом и нонсом, что приёмник 4.2.x, и
    получает ровно то тело, что записано в raw."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_wire_build", BUILD)
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)                         # только константы: awgbot он импортирует в build()
    lines, raws = [], []
    for d in _deviations():
        # hello сопряжения идёт тем же каналом и тем же ключом, что hello слота
        assert d["file"].startswith("link-") or (d["file"] == "join.json" and d["kind"] == "hello"), (
            f"нет правила разбора для {d['file']} — добавь его в этот тест")
        msg = json.loads((WIRE / d["file"]).read_text(encoding="utf-8"))[d["kind"]][int(d["index"])]
        # подпись — нонсом получателя: шлюз → сервер — нонсом сервера, сервер → шлюз — нонсом шлюза; hello — без
        if d["kind"] == "hello":
            nonce = b""
        elif d["file"] == "link-gateway.json":
            nonce = build.SERVER_NONCE
        else:
            nonce = build.CLIENT_NONCE
        lines.append([msg["line"], base64.b64encode(nonce).decode()])
        raws.append(msg["raw"])
    proc = subprocess.run([sys.executable, "-c", _TAG_UNPACK, str(tag_tree)], capture_output=True, text=True,
                          input=json.dumps({"priv": build.DUMMY_LINK_PRIV, "lines": lines}), env=_env(),
                          cwd=str(tag_tree.parent), timeout=60)
    assert proc.returncode == 0, f"gwlink {TAG} не разобрал строку отступления:\n{proc.stderr[-2000:]}"
    got = json.loads(proc.stdout)
    for d, want, have in zip(_deviations(), raws, got):
        assert have == want, (f"{d['file']} {d['kind']}[{d['index']}]: {TAG} разбирает в другое тело — "
                              f"отступление прежней стороной не читается.\n  {TAG}: {have}\n  эталон: {want}")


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
    # шлюз называет возможности прежней формы и сверх них — новую форму канала (отступление из перечня)
    assert hello["caps"] == _load("kinds.json")["caps"]["gateway_hello"] + ["id1"] and "rsvtg1" in hello["caps"], hello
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
