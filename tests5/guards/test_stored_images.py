"""Образы, которые код тега оставил на диске, читаются нынешним кодом (корпус `tests5/fixtures/stored/v<тег>/`).

Два правила хранимого: лишнее поле пропускается (образ мог записать код новее — откат между 5.x — или старше, где
поле ещё было), а новое обязательное поле вводится только с умолчанием — образ прежнего тега его не несёт.
Корпус снимается сборщиком `tests5/fixtures/stored/build.py` перед каждым тегом и копится.

Полнота — по двум перечням кода: ресурсы службы хоста (`RESOURCE`) и файлы её состояния (имена из `core/*/_res.py`
и литералы, приставленные к каталогу состояния или данных): каждый такой файл либо в корпусе, либо в перечне
нехранимого с причиной. Хранимый тип кодека — с файлом корпуса, читатель которого разбирает именно его.

Цена ошибки: после обновления служба хоста считает образ отсутствующим («образа нет» — ресурс не поднимается на её
старте, сверка не возвращает снесённое) или отвечает «принятая не прочитана» — таблица файервола хоста ставится
заново без удержанных значений; факты такта шлюза и живость его линка пропадают до следующего такта; модель интерфейса сервера не по
форме принимается заново из конфига — а пока так не было, все правки интерфейса отказывали насовсем.
"""
from __future__ import annotations

import ast
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Iterable

import pytest

from awgbot.agent.gw.host.store import ALIVE, MODULE, OWNER, SEEN, Alive, Store
from awgbot.agent.kernel.state import State, table_of
from awgbot.core.desired import Desired
from awgbot.core.dns import records
from awgbot.core.fw import drop
from awgbot.core.fw.host import guard
from awgbot.core.iface import prev, store
from awgbot.core.route import hostenv, lanmap, lists, ops, policy, rules, table
from awgbot.proto import codec
from awgbot.proto.errors import ApiError
from tests5.fixtures.stored import build
from tests5.guards.test_stored_fields import STORED as STORED_FIELDS
from tests5.kit.arch import parsed
from tests5.kit.db import kernel_db, module_def

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "awgbot" / "core"
CORPUS = build.HERE
RELEASES = ROOT / "docs" / "releases"
CODEC = ROOT / "awgbot" / "proto" / "codec.py"           # сам кодек передаёт признак дальше переменной


class Unread(AssertionError):
    """Образ не прочитан нынешним читателем."""


# ── полнота: ни ресурс, ни хранимый тип не выпадают из корпуса ───────────────
def _core_resources() -> dict[str, str]:
    """`RESOURCE` модулей службы хоста: имя → файл."""
    found: dict[str, str] = {}
    for path in sorted(CORE.rglob("*.py")):
        for node in parsed(path.read_text(encoding="utf-8")).body:
            target = node.target if isinstance(node, ast.AnnAssign) else \
                node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None
            value = node.value if isinstance(node, (ast.AnnAssign, ast.Assign)) else None
            if isinstance(target, ast.Name) and target.id == "RESOURCE" \
                    and isinstance(value, ast.Constant) and isinstance(value.value, str):
                found[value.value] = str(path.relative_to(ROOT))
    return found


def stored_calls(sources: Iterable[tuple[str, str]]) -> tuple[set[str], list[str]]:
    """Типы, которые код разбирает хранимым (`decode(тип, …, stored=True)`, `codec_of(тип, stored=True)`), и места,
    где признак не литерал (переменная, `**`): по ним тип не узнать — это красный случай."""
    found: set[str] = set()
    unclear: list[str] = []
    for where, text in sources:
        for node in ast.walk(parsed(text)):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if fn not in ("decode", "codec_of"):
                continue
            for k in node.keywords:
                literal = isinstance(k.value, ast.Constant) and isinstance(k.value.value, bool)
                if k.arg is None:
                    unclear.append(f"{where}:{node.lineno} (**)")
                elif k.arg == "stored" and not literal:
                    unclear.append(f"{where}:{node.lineno} (stored не литерал)")
                elif k.arg == "stored" and getattr(k.value, "value", False) is True:
                    tp = node.args[0] if node.args else next((t.value for t in node.keywords if t.arg == "tp"), None)
                    if tp is None:
                        unclear.append(f"{where}:{node.lineno} (тип не назван)")
                    else:
                        found.add(tp.attr if isinstance(tp, ast.Attribute) else getattr(tp, "id", ast.dump(tp)))
    return found, unclear


def _awgbot_sources() -> list[tuple[str, str]]:
    return [(str(p.relative_to(ROOT)), p.read_text(encoding="utf-8"))
            for p in sorted((ROOT / "awgbot").rglob("*.py")) if p != CODEC]


# ── файлы состояния службы хоста: в корпусе или нехранимое с причиной ─────────
# имя на диске → файлы корпуса, которые несут его форму
IN_CORPUS: dict[str, tuple[str, ...]] = {
    "desired": tuple(f"{r}.json" for r in build.IMAGES),
    "iface": (build.MODEL_FILE,),
    "iface-prev": (build.LEFT_FILE,),
}
# имя на диске → почему его формы в корпусе нет
NOT_STORED: dict[str, str] = {
    "dns-records.pending": "отметка: значим только факт файла, содержимое не читается",
    "route-learned.json": "снимок наученных адресов: старше семи суток не возвращается, нечитаемый — пустой со "
                          "строкой журнала и заменяется следующим снимком, наборы снова научит резолвер",
    "link": "временные копии конфигов для скриптов обвязки: живут один ход скрипта, остатки убирает уборка",
    "update-running": "pid установщика: пишет и убирает установщик под своим замком, не по форме — замок свободен",
    "jobs.lock": "файл замка заданий: значим только flock на нём, содержимого нет и оно не читается",
    "backups": "каталог резервных копий: форма копии — у резервной копии агента, служба хоста передаёт файл "
               "сценарию восстановления, не разбирая",
    "restore-pending.tgz.enc": "копия из чата: разовая, служба хоста передаёт её сценарию восстановления не читая",
    "restore-pending.plan.json": "план к копии из чата: разовый, читает сценарий восстановления, служба хоста — нет",
}
_DIRISH = re.compile(r"(?:^|_)(?:state|data|backups)$")    # переменные каталога состояния и данных


def _res_constants() -> dict[str, dict[str, str]]:
    """Строковые постоянные `core/*/_res.py`: модуль → имя → значение."""
    out: dict[str, dict[str, str]] = {}
    for path in sorted(CORE.glob("*/_res.py")):
        consts: dict[str, str] = {}
        for node in parsed(path.read_text(encoding="utf-8")).body:
            target = node.target if isinstance(node, ast.AnnAssign) else \
                node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None
            value = node.value if isinstance(node, (ast.AnnAssign, ast.Assign)) else None
            if isinstance(target, ast.Name) and isinstance(value, ast.Constant) and isinstance(value.value, str):
                consts[target.id] = value.value
        out[f"awgbot.core.{path.parent.name}._res"] = consts
    return out


def _dirish(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Name) and _DIRISH.search(n.id) is not None
               or isinstance(n, ast.Attribute) and _DIRISH.search(n.attr) is not None for n in ast.walk(node))


def state_files(sources: Iterable[tuple[str, str]], res: dict[str, dict[str, str]]) -> dict[str, str]:
    """Имена, которые код приставляет к каталогу состояния или данных (`f"{state}/{ИМЯ}"`, `f"{state}/имя"`,
    `каталог / "имя"`, `host.*_in(каталог, ИМЯ)`): имя на диске → место."""
    found: dict[str, str] = {}
    for where, text in sources:
        tree = parsed(text)
        known = {a.asname or a.name: res[n.module][a.name] for n in ast.walk(tree)
                 if isinstance(n, ast.ImportFrom) and n.module in res for a in n.names if a.name in res[n.module]}

        def part(node: ast.AST) -> str | None:
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value.lstrip("/").split("/")[0] or None
            if isinstance(node, ast.FormattedValue):
                node = node.value
            return known.get(node.id) if isinstance(node, ast.Name) else None

        for node in ast.walk(tree):
            got: str | None = None
            if isinstance(node, ast.JoinedStr):
                vals = node.values
                for i, v in enumerate(vals[:-1]):
                    if isinstance(v, ast.FormattedValue) and _dirish(v.value):
                        nxt = vals[i + 1]
                        if isinstance(nxt, ast.Constant) and nxt.value == "/" and i + 2 < len(vals):
                            got = part(vals[i + 2])
                        elif isinstance(nxt, ast.Constant) and str(nxt.value).startswith("/"):
                            got = part(nxt)
            elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and _dirish(node.left):
                got = part(node.right)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr.endswith("_in") \
                    and len(node.args) >= 2 and _dirish(node.args[0]):
                got = part(node.args[1])
            if got is not None:
                found.setdefault(got, f"{where}:{getattr(node, 'lineno', 0)}")
    return found


def _core_sources() -> list[tuple[str, str]]:
    return [(str(p.relative_to(ROOT)), p.read_text(encoding="utf-8"))
            for p in sorted(CORE.rglob("*.py")) if p.name != "_res.py"]


def test_every_state_file_of_the_host_service_is_in_the_corpus_or_named_not_stored():
    found = state_files(_core_sources(), _res_constants())
    assert {"desired", "iface", "route-learned.json"} <= set(found), \
        f"поиск файлов состояния по awgbot/core сломан: {sorted(found)}"
    assert not set(IN_CORPUS) & set(NOT_STORED)
    named = set(IN_CORPUS) | set(NOT_STORED)
    assert not set(found) - named, \
        "файл состояния службы хоста без записи «в корпусе» или «не хранимое, потому что…»: " \
        + ", ".join(f"{n} ({found[n]})" for n in sorted(set(found) - named))
    values = {v for consts in _res_constants().values() for v in consts.values()}
    assert not named - set(found) - values, f"запись о файле, которого в коде нет: {sorted(named - set(found) - values)}"
    for files in IN_CORPUS.values():
        assert set(files) <= set(build.names())


def test_a_new_state_file_is_found_by_the_search():
    res = {"awgbot.core.x._res": {"NEW": "x-new.json", "OLD": "x-old"}}
    src = ("from awgbot.core.x._res import NEW, OLD\n"
           "a = f\"{p.state}/{NEW}\"\nb = f\"{str(state).rstrip('/')}/x-dir/y\"\nc = Path(paths.state) / 'x-path'\n"
           "d = host.read_in(self._data, OLD)\ne = f\"{other}/{NEW}2\"\n")
    assert set(state_files([("m.py", src)], res)) == {"x-new.json", "x-dir", "x-path", "x-old"}


def test_every_host_resource_has_an_image_in_the_corpus():
    resources = _core_resources()
    assert len(resources) >= 8, "поиск RESOURCE по awgbot/core ничего не нашёл — сторож сломан"
    assert set(build.IMAGES) == set(resources), \
        f"ресурс без образа в корпусе: {sorted(set(resources) - set(build.IMAGES))}; " \
        f"образ без ресурса: {sorted(set(build.IMAGES) - set(resources))}"


def test_every_stored_codec_type_has_an_image_in_the_corpus():
    decoded, unclear = stored_calls(_awgbot_sources())
    assert decoded, "поиск decode/codec_of(..., stored=True) по awgbot ничего не нашёл — сторож сломан"
    assert not unclear, f"признак хранимого не литералом — тип не узнать: {unclear}"
    assert {tp.__name__ for tp in build.STORED} == decoded
    assert set(build.STORED) == set(STORED_FIELDS), "перечни хранимых типов сборщика и сторожа полей разошлись"
    assert set(build.STORED.values()) <= set(build.names())


def test_the_search_of_stored_calls_sees_codec_of_and_flags_a_non_literal_flag():
    src = ("x = codec_of(A, stored=True)\ny = codec.decode(B, raw, stored=True)\nz = decode(C, raw, stored=False)\n"
           "u = codec_of(D, stored=flag)\nv = decode(E, raw, **kw)\nw = raw.decode('utf-8')\n")
    found, unclear = stored_calls([("m.py", src)])
    assert found == {"A", "B"}
    assert [u.split(" ", 1)[0] for u in unclear] == ["m.py:4", "m.py:5"]


@pytest.mark.parametrize("tp", list(build.STORED), ids=lambda tp: tp.__name__)
def test_each_stored_type_is_read_from_its_file_by_its_reader(fresh, tmp_path, tp, caplog, monkeypatch):
    """Лишнее поле в файле типа — и разбор хранимого этого типа говорит о нём журналу: читатель файла разбирает
    именно этот тип (ключ журнала — полное имя типа)."""
    monkeypatch.setattr(codec, "_TOLD", set())
    path = fresh / build.STORED[tp]
    _edit(path, lambda body: _everywhere(body, "stored_probe"))
    caplog.set_level(logging.WARNING, logger="awgbot.proto")
    read(path, tmp_path)
    told = {r.args[0] for r in caplog.records
            if r.name == "awgbot.proto" and isinstance(r.args, tuple) and r.args[1:] == ("stored_probe",)}
    assert f"{tp.__module__}.{tp.__qualname__}" in told, f"{path.name}: разбора {tp.__name__} не было ({told})"


# ── читатели: те же, что у кода ──────────────────────────────────────────────
def _fw_host(desired: Desired, path: Path) -> None:
    # хосту и ядру таблицы чтение принятой не нужно: читает только образ
    reader = guard.Guard(None, desired, image_path=str(path), kernel=object())  # type: ignore[arg-type]
    try:
        reader.accepted()
    except ApiError as e:
        raise Unread(f"{path.name}: {e.name} {e.data}") from None


def _fw_drop(desired: Desired, path: Path) -> None:
    got = drop.Drop(None, desired).get()  # type: ignore[arg-type]
    held = desired.get(drop.RESOURCE)
    if held is None or got.gen != held.gen or len(got.addrs) != len(held.body):
        raise Unread(f"{path.name}: список блокировок прочитан не целиком")


def _pure(read: Callable[[Any], Any], resource: str) -> Callable[[Desired, Path], None]:
    def check(desired: Desired, path: Path) -> None:
        held = desired.get(resource)
        assert held is not None
        try:
            got = read(held.body)
        except (ValueError, TypeError, KeyError) as e:
            raise Unread(f"{path.name}: {type(e).__name__} {e}") from None
        if got is None:
            raise Unread(f"{path.name}: читатель вернул «образа нет»")
    return check


def _policy(body: Any) -> Any:
    image = rules.Image.of(body)
    return None if image.table == 0 else image


def _host_env(desired: Desired, path: Path) -> None:
    if hostenv.HostEnv(None, desired, path="/nonexistent").env() is None:  # type: ignore[arg-type]
        raise Unread(f"{path.name}: значения обвязки не прочитаны")


READERS: dict[str, Callable[[Desired, Path], None]] = {
    guard.RESOURCE: _fw_host,
    drop.RESOURCE: _fw_drop,
    policy.RESOURCE: _pure(_policy, policy.RESOURCE),
    ops.RESOURCE: _pure(table.Image.of, ops.RESOURCE),
    lanmap.RESOURCE: _pure(lanmap.Image.of, lanmap.RESOURCE),
    lists.RESOURCE: _pure(lists.render, lists.RESOURCE),
    hostenv.RESOURCE: _host_env,
    records.RESOURCE: _pure(records.render, records.RESOURCE),
}


def _seen(path: Path, scratch: Path) -> None:
    kernel = kernel_db(scratch / f"{path.parent.name}-seen.sqlite", [module_def(MODULE)])
    with kernel.tx(owner=MODULE):
        State(kernel, table_of(OWNER), owner=MODULE).put(SEEN, path.read_text(encoding="utf-8"))
    if Store(kernel).seen() is None:
        raise Unread(f"{path.name}: факты такта шлюза — «такта не было»")


def _alive(path: Path, scratch: Path) -> None:
    kernel = kernel_db(scratch / f"{path.parent.name}-alive.sqlite", [module_def(MODULE)])
    with kernel.tx(owner=MODULE):
        State(kernel, table_of(OWNER), owner=MODULE).put(ALIVE, path.read_text(encoding="utf-8"))
    # нечитаемую запись читатель отдаёт «не мерили»; образ корпуса заполнен, так что пустой ответ — непрочтение
    if Store(kernel).alive() == Alive():
        raise Unread(f"{path.name}: живость линка шлюза — «не мерили»")


class _Disk:
    """Хост модели интерфейса: читает ровно файл корпуса."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def read(self, _path: str, *, limit: int = 0) -> bytes:
        return self._path.read_bytes()


def _model(path: Path) -> None:
    try:
        got = store.Store(_Disk(path), "/state").load("awg0")  # type: ignore[arg-type]
    except ApiError as e:
        raise Unread(f"{path.name}: {e.name} {e.data}") from None
    if got is None:
        raise Unread(f"{path.name}: модели нет")


def _left(path: Path) -> None:
    # нечитаемую запись читатель отдаёт «выброшенного нет»; образ корпуса заполнен, так что пустой ответ — непрочтение
    if prev.Prev(_Disk(path), "/state").left("awg0") is None:  # type: ignore[arg-type]
        raise Unread(f"{path.name}: запись приёма — «выброшенного нет»")


def read(path: Path, scratch: Path) -> None:
    """Прочитать файл корпуса нынешним читателем; не прочитан — `Unread`."""
    if path.name == build.SEEN_FILE:
        _seen(path, scratch)
        return
    if path.name == build.ALIVE_FILE:
        _alive(path, scratch)
        return
    if path.name == build.MODEL_FILE:
        _model(path)
        return
    if path.name == build.LEFT_FILE:
        _left(path)
        return
    resource = path.name.removesuffix(".json")
    if resource not in READERS:
        raise Unread(f"{path.name}: файл корпуса без читателя")
    if Desired(path.parent).get(resource) is None:
        raise Unread(f"{path.name}: «образа нет»")
    READERS[resource](Desired(path.parent), path)


def test_readers_cover_the_generator():
    assert set(READERS) == set(build.IMAGES)


# ── корпуса тегов ────────────────────────────────────────────────────────────
def _tag_dirs() -> list[Path]:
    return sorted(p for p in CORPUS.iterdir() if p.is_dir() and p.name.startswith("v"))


def corpora_missing(releases: Path, corpus: Path) -> list[str]:
    """Выпуски с 5.0.0 (`docs/releases/v*.json`), у которых нет каталога корпуса."""
    missing = []
    for path in sorted(releases.glob("v*.json")):
        m = re.fullmatch(r"v([0-9]+(?:\.[0-9]+){2,3})", path.stem)
        if m and tuple(int(x) for x in m.group(1).split(".")) >= (5, 0, 0) and not (corpus / path.stem).is_dir():
            missing.append(path.stem)
    return missing


def test_every_release_from_5_0_0_has_its_corpus():
    assert list(RELEASES.glob("v*.json")), "описаний выпусков нет — сторож сломан"
    assert corpora_missing(RELEASES, CORPUS) == [], "выпуск без снятого корпуса (RELEASING, порядок выпуска)"


def test_a_release_without_its_corpus_is_found(tmp_path):
    releases, corpus = tmp_path / "releases", tmp_path / "stored"
    releases.mkdir()
    for tag in ("v4.2.0", "v4.10.0.1", "v5.0.0", "v5.0.1", "v5.1.0.2", "v10.0.0"):
        (releases / f"{tag}.json").write_text("{}", encoding="utf-8")
    (corpus / "v5.0.0").mkdir(parents=True)
    assert corpora_missing(releases, corpus) == ["v10.0.0", "v5.0.1", "v5.1.0.2"]


def test_images_of_every_tag_are_read_by_the_current_code(tmp_path):
    for tag in _tag_dirs():
        files = sorted(p for p in tag.iterdir() if p.is_file())
        assert files, f"{tag.name}: каталог корпуса пуст"
        for path in files:
            read(path, tmp_path)


# ── тот же сторож на корпусе нынешнего кода ──────────────────────────────────
@pytest.fixture
def fresh(tmp_path) -> Path:
    dest = tmp_path / "v0.0.0"
    build.write(dest)
    return dest


def test_the_generator_writes_one_file_per_resource_and_the_gateway_facts(fresh):
    assert sorted(p.name for p in fresh.iterdir()) == list(build.names())
    for resource in build.IMAGES:
        raw = json.loads((fresh / f"{resource}.json").read_text(encoding="utf-8"))
        assert set(raw) == {"gen", "body"} and raw["gen"] == build.GEN


def test_the_generator_is_reproducible(tmp_path):
    a, b = build.write(tmp_path / "a"), build.write(tmp_path / "b")
    assert [p.read_bytes() for p in a] == [p.read_bytes() for p in b]


def test_a_corpus_of_the_current_code_is_read(fresh, tmp_path):
    for path in sorted(fresh.iterdir()):
        read(path, tmp_path)


def _edit(path: Path, change: Callable[[Any], None]) -> None:
    if path.name in (build.SEEN_FILE, build.ALIVE_FILE, build.MODEL_FILE, build.LEFT_FILE):  # весь файл — значение
        doc = json.loads(path.read_text(encoding="utf-8"))
        change(doc)
        path.write_text(json.dumps(doc), encoding="utf-8")
        return
    raw = json.loads(path.read_text(encoding="utf-8"))
    change(raw["body"])
    path.write_text(json.dumps(raw), encoding="utf-8")


def _everywhere(doc: Any, key: str) -> None:
    """Лишнее поле в каждую запись — как образ, записанный кодом новее."""
    if isinstance(doc, dict):
        for value in list(doc.values()):
            _everywhere(value, key)
        doc[key] = {"later": [1, "x"]}
    elif isinstance(doc, list):
        for value in doc:
            _everywhere(value, key)


def test_an_image_with_a_field_this_code_does_not_know_is_read(fresh, tmp_path):
    def top(body: Any) -> None:
        if isinstance(body, dict):
            body["later_field"] = 7

    for path in sorted(fresh.iterdir()):
        # у записей кодека — в каждую вложенную; ручные разборщики знают только верхний уровень образа
        if path.name in (build.SEEN_FILE, build.ALIVE_FILE, f"{guard.RESOURCE}.json"):
            _edit(path, lambda body: _everywhere(body, "later_field"))
        else:
            _edit(path, top)
        read(path, tmp_path)


MISSING = [
    (f"{guard.RESOURCE}.json", lambda b: b["spec"].pop("ssh_port")),
    (f"{guard.RESOURCE}.json", lambda b: b["spec"]["ssh_notes"][0].pop("nets")),
    (f"{guard.RESOURCE}.json", lambda b: b["spec"]["quarantine_pairs"][0].pop("gw")),
    (build.SEEN_FILE, lambda b: b.pop("link")),
    (build.SEEN_FILE, lambda b: b["link"].pop("at")),
    (build.SEEN_FILE, lambda b: b["plumbing"].pop("installed")),
    (f"{hostenv.RESOURCE}.json", lambda b: b.pop("subnet")),
    (f"{policy.RESOURCE}.json", lambda b: b.pop("table")),
    (f"{ops.RESOURCE}.json", lambda b: b.pop("rules")),
    (f"{records.RESOURCE}.json", lambda b: b.pop("items")),
    (build.MODEL_FILE, lambda b: b.pop("priv")),
    (build.MODEL_FILE, lambda b: b.pop("port")),
    (build.MODEL_FILE, lambda b: b.pop("peers")),
    (build.LEFT_FILE, lambda b: b.pop("stamp")),
    (build.LEFT_FILE, lambda b: b.pop("keys")),
    (build.LEFT_FILE, lambda b: b.pop("peer_keys")),
    (build.LEFT_FILE, lambda b: b.pop("peers")),
]


@pytest.mark.parametrize("name, change", MISSING, ids=[f"{n}-{i}" for i, (n, _) in enumerate(MISSING)])
def test_an_image_without_a_required_field_is_not_read(fresh, tmp_path, name, change):
    path = fresh / name
    _edit(path, change)
    with pytest.raises(Unread):
        read(path, tmp_path)
