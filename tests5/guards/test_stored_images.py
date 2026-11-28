"""Образы, которые код тега оставил на диске, читаются нынешним кодом (корпус `tests5/fixtures/stored/v<тег>/`).

Два правила хранимого: лишнее поле пропускается (образ мог записать код новее — откат между 5.x — или старше, где
поле ещё было), а новое обязательное поле вводится только с умолчанием — образ прежнего тега его не несёт.
Корпус снимается сборщиком `tests5/fixtures/stored/build.py` перед каждым тегом и копится.

Цена ошибки: после обновления служба хоста считает образ отсутствующим («образа нет» — ресурс не поднимается на её
старте, сверка не возвращает снесённое) или отвечает «принятая не прочитана» — таблица файервола хоста ставится
заново без удержанных значений; факты такта шлюза пропадают до следующего такта.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Callable

import pytest

from awgbot.agent.gw.host.store import MODULE, OWNER, SEEN, Store, table_of
from awgbot.agent.kernel.state import State
from awgbot.core.desired import Desired
from awgbot.core.dns import records
from awgbot.core.fw import drop
from awgbot.core.fw.host import guard
from awgbot.core.route import hostenv, lanmap, lists, ops, policy, rules, table
from awgbot.proto.errors import ApiError
from tests5.fixtures.stored import build
from tests5.guards.test_stored_fields import STORED as STORED_FIELDS
from tests5.kit.db import kernel_db, module_def

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "awgbot" / "core"
CORPUS = build.HERE


class Unread(AssertionError):
    """Образ не прочитан нынешним читателем."""


# ── полнота: ни ресурс, ни хранимый тип не выпадают из корпуса ───────────────
def _core_resources() -> dict[str, str]:
    """`RESOURCE` модулей службы хоста: имя → файл."""
    found: dict[str, str] = {}
    for path in sorted(CORE.rglob("*.py")):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            target = node.target if isinstance(node, ast.AnnAssign) else \
                node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None
            value = node.value if isinstance(node, (ast.AnnAssign, ast.Assign)) else None
            if isinstance(target, ast.Name) and target.id == "RESOURCE" \
                    and isinstance(value, ast.Constant) and isinstance(value.value, str):
                found[value.value] = str(path.relative_to(ROOT))
    return found


def _stored_decodes() -> set[str]:
    """Типы, которые код читает `decode(тип, …, stored=True)`."""
    found: set[str] = set()
    for path in sorted((ROOT / "awgbot").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            stored = any(k.arg == "stored" and isinstance(k.value, ast.Constant) and k.value.value is True
                         for k in node.keywords)
            if fn == "decode" and stored:
                tp = node.args[0]
                found.add(tp.attr if isinstance(tp, ast.Attribute) else getattr(tp, "id", ast.dump(tp)))
    return found


def test_every_host_resource_has_an_image_in_the_corpus():
    resources = _core_resources()
    assert len(resources) >= 8, "поиск RESOURCE по awgbot/core ничего не нашёл — сторож сломан"
    assert set(build.IMAGES) == set(resources), \
        f"ресурс без образа в корпусе: {sorted(set(resources) - set(build.IMAGES))}; " \
        f"образ без ресурса: {sorted(set(build.IMAGES) - set(resources))}"


def test_every_stored_codec_type_has_an_image_in_the_corpus():
    decoded = _stored_decodes()
    assert decoded, "поиск decode(..., stored=True) по awgbot ничего не нашёл — сторож сломан"
    assert {tp.__name__ for tp in build.STORED} == decoded
    assert set(build.STORED) == set(STORED_FIELDS), "перечни хранимых типов сборщика и сторожа полей разошлись"


# ── читатели: те же, что у кода ──────────────────────────────────────────────
def _fw_host(desired: Desired, path: Path) -> None:
    # хосту и ядру таблицы чтение принятой не нужно: читает только образ
    reader = guard.Guard(None, desired, mark=None, image_path=str(path), timers=False, kernel=object())  # type: ignore[arg-type]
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


def read(path: Path, scratch: Path) -> None:
    """Прочитать файл корпуса нынешним читателем; не прочитан — `Unread`."""
    if path.name == build.SEEN_FILE:
        _seen(path, scratch)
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
    if path.name == build.SEEN_FILE:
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
        if path.name in (build.SEEN_FILE, f"{guard.RESOURCE}.json"):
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
]


@pytest.mark.parametrize("name, change", MISSING, ids=[f"{n}-{i}" for i, (n, _) in enumerate(MISSING)])
def test_an_image_without_a_required_field_is_not_read(fresh, tmp_path, name, change):
    path = fresh / name
    _edit(path, change)
    with pytest.raises(Unread):
        read(path, tmp_path)
