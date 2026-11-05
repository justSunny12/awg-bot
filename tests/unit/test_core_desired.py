"""Принятое желаемое состояние ресурсов core (core/desired.py).

Цена ошибки: образ — то, по чему core после перезапуска поднимает ограждение
(таблицы файервола, карантин, DROP блокировок), а такт сверяет хост. Тот же
образ, применённый заново, — лишние перезаливки таблиц и разрывы на каждом
повторе команды; запоздавшая команда со старым поколением, принятая поверх
новой, — откат файервола к прежним правилам; запись образа до успеха
применения — core считает стоящим на хосте то, чего на нём нет, и такт не
чинит; наполовину записанный файл после сбоя питания или битый файл,
роняющий чтение, — core не поднимает ограждение вовсе; две команды одному
ресурсу, применяемые разом, — хост в смеси двух образов.
"""
import json
import logging
import os
import threading

import pytest

from awgbot.core import desired as desiredmod
from awgbot.core.desired import Desired, Image, digest
from awgbot.proto.errors import ApiError
from awgbot.proto.types import INT_MAX, Applied

pytestmark = pytest.mark.unit


class _Apply:
    """Применение образа на хост: копит, с каким прежним образом звали;
    `fail` — исключение, которым откажет следующий вызов."""

    def __init__(self):
        self.calls: list[Image | None] = []
        self.fail: BaseException | None = None

    def __call__(self, held):
        self.calls.append(held)
        if self.fail is not None:
            err, self.fail = self.fail, None
            raise err


@pytest.fixture
def store(tmp_path):
    d = Desired(tmp_path / "desired")
    d.open()
    return d


@pytest.fixture
def apply():
    return _Apply()


def _file(store, name):
    return store._root / f"{name}.json"


def _listing(store):
    return sorted(os.listdir(store._root))


# ── путь команды ────────────────────────────────────────────────────────────

def test_first_image_is_applied_and_written(store, apply):
    body = {"peers": [{"key": "k1"}], "port": 51820}
    assert store.put("iface:awg0", body, 1, apply) == Applied(True, 1)
    assert apply.calls == [None], "первый образ применяется с прежним «нет»"
    img = store.get("iface:awg0")
    assert (img.gen, img.body, img.digest) == (1, body, digest(body))
    assert json.loads(_file(store, "iface:awg0").read_bytes()) == {"gen": 1, "body": body}


def test_same_image_same_gen_does_not_touch_host(store, apply):
    store.put("fw.host", {"a": 1}, 3, apply)
    assert store.put("fw.host", {"a": 1}, 3, apply) == Applied(False, 3)
    assert len(apply.calls) == 1, "повтор той же команды применил образ заново"


def test_same_image_newer_gen_records_gen_without_apply(store, apply):
    store.put("fw.host", {"a": 1}, 3, apply)
    assert store.put("fw.host", {"a": 1}, 7, apply) == Applied(False, 7)
    assert len(apply.calls) == 1, "тот же образ с новым поколением применён на хост"
    assert store.get("fw.host").gen == 7, "новое поколение того же образа не запомнено"


def test_new_image_newer_gen_applies_with_previous(store, apply):
    store.put("fw.host", {"a": 1}, 1, apply)
    assert store.put("fw.host", {"a": 2}, 2, apply) == Applied(True, 2)
    prev = apply.calls[-1]
    assert (prev.gen, prev.body) == (1, {"a": 1}), "применение не получило прежний образ"
    assert store.get("fw.host").body == {"a": 2}


@pytest.mark.parametrize("body,gen", [({"a": 1}, 4), ({"a": 2}, 4), ({"a": 2}, 5)],
                         ids=["older_same_body", "older_other_body", "same_gen_other_body"])
def test_not_newer_gen_with_other_image_is_stale(store, apply, body, gen):
    """Поколение меньше принятого — `stale` при любом образе; то же поколение с
    другим образом — тоже `stale`. Хост не трогается, запись прежняя."""
    store.put("fw.host", {"a": 1}, 5, apply)
    before = _file(store, "fw.host").read_bytes()
    calls = len(apply.calls)
    with pytest.raises(ApiError) as ei:
        store.put("fw.host", body, gen, apply)
    assert ei.value.name == "stale" and ei.value.data == {"gen": 5}, (ei.value.name, ei.value.data)
    assert len(apply.calls) == calls, "запоздавшая команда дошла до хоста"
    assert _file(store, "fw.host").read_bytes() == before


@pytest.mark.parametrize("fail", [ApiError("failed", {"cmd": "nft", "code": 1, "tail": "x"}),
                                  RuntimeError("boom")], ids=["api_error", "any_error"])
def test_failed_apply_keeps_record_and_next_put_applies_again(store, apply, fail):
    store.put("fw.host", {"a": 1}, 1, apply)
    before = _file(store, "fw.host").read_bytes()
    apply.fail = fail
    with pytest.raises(type(fail)):
        store.put("fw.host", {"a": 2}, 2, apply)
    assert _file(store, "fw.host").read_bytes() == before, "запись сменилась при отказе применения"
    assert store.get("fw.host").body == {"a": 1}
    assert store.put("fw.host", {"a": 2}, 2, apply) == Applied(True, 2)
    assert len(apply.calls) == 3, "повтор после отказа не применил образ"


def test_failed_first_apply_leaves_no_record(store, apply):
    apply.fail = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        store.put("zone@a-1", {"x": 1}, 1, apply)
    assert store.get("zone@a-1") is None and _listing(store) == []
    assert store.put("zone@a-1", {"x": 1}, 1, apply) == Applied(True, 1)


def test_images_compare_by_meaning_not_key_order(store, apply):
    store.put("r", {"a": 1, "b": {"x": [1, 2], "y": "я"}}, 1, apply)
    assert store.put("r", {"b": {"y": "я", "x": [1, 2]}, "a": 1}, 1, apply) == Applied(False, 1)
    assert len(apply.calls) == 1


def test_list_order_is_part_of_the_image(store, apply):
    store.put("r", {"rules": [1, 2]}, 1, apply)
    assert store.put("r", {"rules": [2, 1]}, 2, apply) == Applied(True, 2)
    with pytest.raises(ApiError) as ei:
        store.put("r", {"rules": [1, 2]}, 2, apply)
    assert ei.value.name == "stale"


# ── запись и права ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("broken", ["replace", "fsync"])
def test_failed_write_keeps_old_file_and_leaves_no_temp(store, apply, monkeypatch, broken):
    store.put("fw.host", {"a": 1}, 1, apply)
    before = _file(store, "fw.host").read_bytes()

    def boom(*a, **kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(desiredmod.os, broken, boom)
    with pytest.raises(OSError):
        store.put("fw.host", {"a": 2}, 2, apply)
    monkeypatch.undo()
    assert _file(store, "fw.host").read_bytes() == before, "сбой записи испортил прежний образ"
    assert _listing(store) == ["fw.host.json"], f"остался временный файл: {_listing(store)}"
    assert store.get("fw.host").body == {"a": 1}


def test_write_replaces_file_not_rewrites_in_place(store, apply):
    store.put("fw.host", {"a": 1}, 1, apply)
    with open(_file(store, "fw.host"), "rb") as reader:
        store.put("fw.host", {"a": 2}, 2, apply)
        assert json.loads(reader.read())["body"] == {"a": 1}, "образ переписан на месте, а не подменён"


@pytest.fixture
def umask():
    saved = os.umask(0o022)
    os.umask(saved)
    yield lambda m: os.umask(m)
    os.umask(saved)


@pytest.mark.parametrize("mask", [0o000, 0o022, 0o077])
def test_image_file_is_0600_and_folder_0700(tmp_path, apply, umask, mask):
    umask(mask)
    d = Desired(tmp_path / "a" / "desired")
    d.open()
    d.put("fw.host", {"k": "secret"}, 1, apply)
    assert os.stat(d._root).st_mode & 0o7777 == 0o700
    assert os.stat(_file(d, "fw.host")).st_mode & 0o7777 == 0o600, oct(os.stat(_file(d, "fw.host")).st_mode)


def test_open_closes_existing_folder_to_0700(tmp_path):
    root = tmp_path / "desired"
    root.mkdir(mode=0o755)
    os.chmod(root, 0o755)
    Desired(root).open()
    assert os.stat(root).st_mode & 0o7777 == 0o700, "каталог образов остался открыт остальным"


# ── битый файл ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", [
    b"not json", b"", b'{"gen": 1, "body": ', b"\xff\xfe", b"[1, 2]", b'"text"',
    b'{"body": {"a": 1}}', b'{"gen": 1}', b'{"gen": -1, "body": 1}', b'{"gen": "1", "body": 1}',
    b'{"gen": true, "body": 1}', b'{"gen": 1.0, "body": 1}', b'{"gen": 9223372036854775808, "body": 1}',
], ids=["text", "empty", "cut", "bytes", "list", "string", "no_gen", "no_body", "negative", "gen_str",
        "gen_true", "gen_float", "gen_over"])
def test_broken_image_file_counts_as_absent_with_one_error_line(store, apply, caplog, raw):
    _file(store, "fw.host").write_bytes(raw)
    with caplog.at_level(logging.DEBUG, logger="awgbot.core"):
        assert store.get("fw.host") is None
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and "fw.host" in errors[0].getMessage(), [r.getMessage() for r in caplog.records]
    assert store.put("fw.host", {"a": 1}, 1, apply) == Applied(True, 1)
    assert apply.calls == [None], "битый образ не считался отсутствующим"
    assert store.get("fw.host").body == {"a": 1}


def test_image_file_with_nan_counts_as_absent(store, apply, caplog):
    """`NaN` в файле JSON разбирает, но отпечаток его не принимает: файл
    битый, а не исключение из чтения, роняющее подъём ограждения."""
    _file(store, "fw.host").write_bytes(b'{"gen": 1, "body": NaN}')
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        assert store.get("fw.host") is None
    assert store.put("fw.host", {"a": 1}, 2, apply) == Applied(True, 2)


# ── имена и поколения ──────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["iface:awg0", "fw.host", "zone@a-1", "a", "0_x", "a" * 96])
def test_good_resource_names(store, apply, name):
    assert store.put(name, {"n": name}, 1, apply) == Applied(True, 1)
    assert store.get(name).body == {"n": name}
    assert store.drop(name) is True


@pytest.mark.parametrize("name", ["", "a/b", "..", ".", ".hidden", "Awg0", "IFACE", "a" * 97, "-a", "_a",
                                  "a b", "a\0b", "a\nb", "я"])
def test_bad_resource_names_are_refused_everywhere(store, apply, name):
    for call in (lambda: store.put(name, {}, 1, apply), lambda: store.get(name), lambda: store.drop(name)):
        with pytest.raises(ValueError):
            call()
    assert apply.calls == [] and _listing(store) == []


def test_names_lists_only_own_images_sorted(store, apply):
    for name in ("zone@b", "fw.host", "iface:awg0"):
        store.put(name, {}, 1, apply)
    for junk in (".fw.host.json.tmp", ".hidden.json", "Upper.json", "readme.txt", "x.json.bak"):
        (store._root / junk).write_bytes(b"{}")
    assert store.names() == ("fw.host", "iface:awg0", "zone@b")


def test_names_of_empty_store(store):
    assert store.names() == ()


@pytest.mark.parametrize("gen", [-1, INT_MAX + 1, True, False, "1", 1.0, None])
def test_bad_generation_is_invalid(store, apply, gen):
    with pytest.raises(ApiError) as ei:
        store.put("fw.host", {}, gen, apply)
    assert ei.value.name == "invalid" and ei.value.data.get("path") == "$.gen", ei.value.data
    assert apply.calls == [] and _listing(store) == []


def test_generation_bounds_are_accepted(store, apply):
    assert store.put("a", {}, 0, apply) == Applied(True, 0)
    assert store.put("b", {}, INT_MAX, apply) == Applied(True, INT_MAX)
    assert store.get("b").gen == INT_MAX


def test_drop_removes_image(store, apply):
    store.put("fw.host", {"a": 1}, 4, apply)
    assert store.drop("fw.host") is True
    assert store.get("fw.host") is None and store.names() == ()
    assert store.drop("fw.host") is False
    assert store.put("fw.host", {"a": 1}, 1, apply) == Applied(True, 1), "после снятия поколение начинается заново"


# ── замок на ресурс ─────────────────────────────────────────────────────────

def test_puts_to_one_resource_do_not_overlap(store):
    """Вторая команда тому же ресурсу ждёт конца применения первой: применения
    не пересекаются, оба образа приняты по порядку."""
    trace: list[str] = []
    first_in, second_in = threading.Event(), threading.Event()
    results: dict[str, object] = {}

    def apply_first(held):
        trace.append("first+")
        first_in.set()
        second_in.wait(0.5)                     # без замка второй войдёт сюда за это время
        trace.append("first-")

    def apply_second(held):
        trace.append("second+")
        second_in.set()
        trace.append("second-")

    def go(key, body, gen, fn):
        try:
            results[key] = store.put("fw.host", body, gen, fn)
        except ApiError as e:
            results[key] = e.name

    a = threading.Thread(target=go, args=("first", {"v": 1}, 1, apply_first))
    a.start()
    assert first_in.wait(5)
    b = threading.Thread(target=go, args=("second", {"v": 2}, 2, apply_second))
    b.start()
    a.join(10)
    b.join(10)
    assert trace == ["first+", "first-", "second+", "second-"], f"применения пересеклись: {trace}"
    assert results == {"first": Applied(True, 1), "second": Applied(True, 2)}, results
    assert store.get("fw.host").body == {"v": 2}


def test_late_older_put_after_newer_is_stale(store):
    """Новое поколение принято раньше — запоздавшее старое получает `stale`,
    даже если пришло, пока новое применялось."""
    in_apply, release = threading.Event(), threading.Event()
    results = {}

    def slow(held):
        in_apply.set()
        release.wait(5)

    def go(key, body, gen, fn):
        try:
            results[key] = store.put("fw.host", body, gen, fn)
        except ApiError as e:
            results[key] = (e.name, e.data)

    a = threading.Thread(target=go, args=("new", {"v": 2}, 2, slow))
    a.start()
    assert in_apply.wait(5)
    b = threading.Thread(target=go, args=("old", {"v": 1}, 1, lambda held: results.setdefault("old_applied", 1)))
    b.start()
    release.set()
    a.join(10)
    b.join(10)
    assert results == {"new": Applied(True, 2), "old": ("stale", {"gen": 2})}, results


def test_puts_to_different_resources_do_not_wait(store):
    """Долгое применение одного ресурса не задерживает команду другому."""
    in_apply, other_done = threading.Event(), threading.Event()
    seen = {}

    def slow(held):
        in_apply.set()
        seen["other_done_while_inside"] = other_done.wait(5)

    a = threading.Thread(target=lambda: store.put("iface:awg0", {"v": 1}, 1, slow))
    a.start()
    try:
        assert in_apply.wait(5)
        b = threading.Thread(target=lambda: (store.put("fw.host", {"v": 1}, 1, lambda held: None), other_done.set()))
        b.start()
        b.join(10)
    finally:
        other_done.set()
        a.join(10)
    assert seen["other_done_while_inside"] is True, "команда другому ресурсу ждала чужого применения"
