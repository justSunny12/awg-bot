"""Осмотр и запуск восстановления: секрет вне отпечатка повтора, предел присланного файла, приготовленная
копия вместо резервной, один запуск при двух нажатиях разом, слова причин и плана.

Цена ошибки: хэш фразы с терминала лежит сутки в хранилище повторов; файл на гигабайты читается в память
агента; два нажатия запускают два восстановления; человек видит «не похоже на копию» вместо того, что
делать; план молчит, что устройства этого сервера потеряют доступ.
"""
from __future__ import annotations

import dataclasses
import enum
import importlib
import os
import re
import threading
import types as _types
import typing
from pathlib import Path
from typing import Annotated, Any, Literal, Union, get_args, get_origin, get_type_hints

import pytest

from awgbot.agent.backups import _crypto, _inspect
from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups import model
from awgbot.agent.backups.model import FileName, Inspection, Phrase
from awgbot.agent.serve import ACTORS, CLASSES
from awgbot.agent.wire.gwchan import relay
from awgbot.proto.codec import MethodCodec, SchemaError, secret_in
from awgbot.proto.dispatch import Dispatcher, _print
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import Request
from awgbot.proto.idem import MemoryIdem, Outcome
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import SECRETS, Fd, Hidden
from tests5.kit.arch import ROOT
from awgbot.render import restore as words

from ._make import PHRASE, UNIT, why


class _Inspect(backups_api.Api):
    """Исполнитель осмотра: отказывает, но запрос уже прошёл через хранилище повторов."""

    def inspect(self, blob: Fd, filename: FileName = "", phrase: Phrase | None = None) -> Inspection:
        os.close(blob)
        raise ApiError("failed", {"why": model.WRONG_PHRASE})


class _Kept(MemoryIdem):
    """Хранилище повторов, которое помнит отпечатки, с которыми к нему пришли."""

    def __init__(self) -> None:
        super().__init__()
        self.prints: list[str] = []

    def begin(self, scope: str, key: str, print_: str) -> Outcome | None:
        self.prints.append(print_)
        return super().begin(scope, key, print_)


def _inspect_print(phrase: str, name: str) -> str:
    kept = _Kept()
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"cli"}), actor_rules=ACTORS, idem=kept)
    disp.add("backups", backups_api.Api, _Inspect(), only=frozenset({"inspect"}))
    r, w = os.pipe()
    os.close(w)
    try:
        with pytest.raises(RemoteError):
            InProc(disp, client="cli", part="cli", via="agent").call(
                "backups.inspect", {"blob": 0, "filename": name, "phrase": phrase}, actor="cli:root",
                idem="cli-DUMMY.1", fds=[r])
    finally:
        os.close(r)
    [got] = kept.prints
    return got


def test_the_phrase_is_not_in_the_print_of_a_repeat():
    """Отпечаток, который диспетчер кладёт в хранилище повторов, от фразы не зависит; от прочих полей — да."""
    assert _inspect_print("DUMMY-one", "x.tgz.enc") == _inspect_print("DUMMY-two", "x.tgz.enc")
    assert _inspect_print("DUMMY-one", "x.tgz.enc") != _inspect_print("DUMMY-one", "y.tgz.enc")


def _contracts() -> list[tuple[str, type]]:
    """Все договоры агента и службы хоста: (имя модуля на проводе, класс `Api`)."""
    out = []
    for part in ("agent", "core"):
        for path in sorted((ROOT / "awgbot" / part).rglob("api.py")):
            rel = path.relative_to(ROOT).with_suffix("")
            mod = importlib.import_module(".".join(rel.parts))
            if isinstance(getattr(mod, "Api", None), type):
                out.append((".".join(rel.parts[2:-1]), mod.Api))
    return out


def test_no_hidden_value_reaches_the_print_of_any_operation():
    """Свойство по всем операциям: значение поля с пометой секрета (`Hidden()`, `WgPriv`) в отпечаток повтора
    не входит, остальные поля — входят."""
    seen = set()
    for module, api in _contracts():
        for name, fn in ops_of(api, module).items():
            try:
                codec = MethodCodec(fn, owner=module)
            except SchemaError:                # провод такую операцию не носит — и отпечатка у неё нет
                hints = get_type_hints(fn, include_extras=True)
                assert not [k for k, v in hints.items() if k != "return" and secret_in(v)], f"{module}.{name}"
                continue
            if not codec.secret_params:
                continue
            seen.add(f"{module}.{name}")
            other = [p.name for p in codec.params if p.name not in codec.secret_params]
            base = {p: "DUMMY" for p in other}
            one = _print(Request(f"{module}.{name}", {**base, **{p: "DUMMY-one" for p in codec.secret_params}}),
                         codec.secret_types)
            two = _print(Request(f"{module}.{name}", {**base, **{p: "DUMMY-two" for p in codec.secret_params}}),
                         codec.secret_types)
            assert one == two, f"{module}.{name}: секрет в отпечатке повтора"
            if other:
                moved = _print(Request(f"{module}.{name}", {**base, other[0]: "DUMMY-other"}), codec.secret_types)
                assert moved != one, f"{module}.{name}: отпечаток не различает поле {other[0]}"
    assert {"backups.inspect", "backups.phrase_set"} <= seen, f"секреты договора копий не найдены: {sorted(seen)}"
    assert len(seen) >= 4, f"операций с секретом подозрительно мало — проверка пуста: {sorted(seen)}"


Leaf = tuple[tuple[Any, ...], bool]                  # путь до листа в образе провода, секрет ли он


def _leaf_secret(tp: Any) -> bool:
    try:
        if tp in SECRETS:
            return True
    except TypeError:
        pass
    return get_origin(tp) is Annotated and any(isinstance(m, Hidden) for m in get_args(tp)[1:])


def _sample(tp: Any, bound: dict[Any, Any] | None = None, secret: bool = False) -> tuple[Any, list[Leaf]]:
    """Значение типа в образе провода и его листья: по одному элементу в каждом наборе, все поля записей."""
    bound = bound or {}
    if isinstance(tp, typing.TypeVar):
        return _sample(bound[tp], bound, secret)
    secret = secret or _leaf_secret(tp)
    origin = get_origin(tp)
    if origin is Annotated:
        return _sample(get_args(tp)[0], bound, secret)
    if getattr(tp, "__supertype__", None) is not None:
        return _sample(tp.__supertype__, bound, secret)
    if origin is Literal:
        return get_args(tp)[0], [((), secret)]
    if origin in (Union, _types.UnionType):
        return _sample(next(a for a in get_args(tp) if a is not type(None)), bound, secret)
    if origin in (tuple, list):
        v, leaves = _sample(get_args(tp)[0], bound, secret)
        return [v], [((0, *p), s) for p, s in leaves]
    if origin is dict:
        v, leaves = _sample(get_args(tp)[1], bound, secret)
        return {"k": v}, [(("k", *p), s) for p, s in leaves]
    if isinstance(tp, type) and issubclass(tp, enum.StrEnum):
        return next(iter(tp)).value, [((), secret)]
    target = origin if origin is not None else tp
    if isinstance(target, type) and dataclasses.is_dataclass(target):
        inner = {**bound, **dict(zip(getattr(target, "__parameters__", ()), get_args(tp)))}
        hints = get_type_hints(target, include_extras=True)
        out: dict[str, Any] = {}
        leaves: list[Leaf] = []
        for f in dataclasses.fields(target):
            out[f.name], sub = _sample(hints[f.name], inner, secret)
            leaves += [((f.name, *p), s) for p, s in sub]
        return out, leaves
    value = {int: 1, bool: True, str: "DUMMY"}.get(tp)
    return value, ([((), secret)] if value is not None else [])


def _moved(wire: Any, path: tuple[Any, ...]) -> Any:
    if not path:
        return not wire if isinstance(wire, bool) else wire + 1 if isinstance(wire, int) else f"{wire}-other"
    head, *rest = path
    out = list(wire) if isinstance(wire, list) else dict(wire)
    out[head] = _moved(wire[head], tuple(rest))
    return out


def test_only_the_secret_leaves_are_out_of_the_print_of_any_operation():
    """Свойство по всем операциям с секретом: изменение секретного листа отпечаток не меняет, изменение любого
    несекретного — в том числе соседа секрета в одной записи (логин, хост, порт ящика рядом с паролем) — меняет."""
    nested = set()
    for module, api in _contracts():
        for name, fn in ops_of(api, module).items():
            try:
                codec = MethodCodec(fn, owner=module)
            except SchemaError:
                continue
            if not codec.secret_params:
                continue
            hints = get_type_hints(fn, include_extras=True)
            params: dict[str, Any] = {}
            leaves: list[tuple[str, tuple[Any, ...], bool]] = []
            for p in codec.params:
                params[p.name], sub = (0, [((), False)]) if hints[p.name] is Fd else _sample(hints[p.name])
                leaves += [(p.name, path, secret) for path, secret in sub]
            op = f"{module}.{name}"
            base = _print(Request(op, params), codec.secret_types)
            for pname, path, secret in leaves:
                moved = _print(Request(op, {**params, pname: _moved(params[pname], path)}), codec.secret_types)
                where = ".".join(str(x) for x in (pname, *path))
                if secret:
                    assert moved == base, f"{op}: секрет {where} в отпечатке повтора"
                else:
                    assert moved != base, f"{op}: отпечаток не различает {where}"
                    if pname in codec.secret_params:
                        nested.add(f"{op}:{where}")
    assert {"notify.mail.put:draft.login", "notify.mail.put:draft.imap_port"} <= nested, sorted(nested)


def test_one_limit_for_a_sent_copy():
    assert model.COPY_IN_MAX >= relay.MAX_BYTES and words.COPY_IN_MB * 1024 * 1024 == model.COPY_IN_MAX


def test_a_file_over_the_limit_is_refused_by_its_own_code(b, monkeypatch):
    b.phrase(PHRASE)
    made = b.api.make()
    data = b.copy_bytes(made.names[0])
    monkeypatch.setattr(_inspect, "COPY_IN_MAX", len(data) - 1)
    with pytest.raises(Exception) as e:
        b.api.inspect(b.blob(data), "x.tgz.enc")
    assert why(e.value)[1] == model.TOO_BIG


def test_a_prepared_copy_sent_as_a_file_is_not_called_too_old(b):
    b.phrase(PHRASE)
    with pytest.raises(Exception) as e:
        b.api.inspect(b.blob(_crypto.seal(b"DUMMY" * 20, _crypto.new_key())), "x.tgz.enc")
    assert why(e.value)[1] == model.PREPARED


def test_two_presses_at_once_launch_once(b):
    b.phrase(PHRASE)
    made = b.api.make()
    fp = b.api.inspect(b.blob(b.copy_bytes(made.names[0])), "x.tgz.enc").fp

    def launched(**_kw: object) -> str:
        # служба хоста отвечает на запуск, когда установщик уже взял замок установки: без этого второе
        # нажатие, пришедшее после ответа первому (так бывает под нагрузкой), сочло бы сценарий не дошедшим
        # до остановки частей и честно ответило бы «нет файла»
        b.w.install_busy = True
        return UNIT
    b.w.host.reset("update.restore").answer_with("update.restore", launched)
    got: list[str] = []
    start = threading.Barrier(2)

    def press() -> None:
        start.wait()
        try:
            got.append(str(b.api.restore(fp)))
        except Exception as e:                                     # noqa: BLE001
            got.append(str(why(e)[1]))
    ts = [threading.Thread(target=press) for _ in range(2)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert sorted(got)[0] != model.RUNNING and got.count(model.RUNNING) == 1, got
    assert len(b.w.host.calls_of("update.restore")) == 1


# коды отказа фразы и снятия копии — не пути осмотра и запуска: их слова у экранов копий
_ELSEWHERE = {model.SHORT, model.HOST}


def _refusal_codes() -> set[str]:
    """Все коды `failed` из раздела причин отказа договора копий."""
    text = Path(model.__file__).read_text(encoding="utf-8")
    part = text[text.index("# ── причины отказа"):text.index("# ── настройки")]
    return {getattr(model, n) for n in re.findall(r"^([A-Z_]+): Final = \"", part, re.M)}


def test_every_refusal_of_inspect_and_restore_has_words():
    codes = _refusal_codes() - _ELSEWHERE
    assert {model.TOO_BIG, model.PREPARED, model.LAUNCH, model.RUNNING} <= codes, "раздел причин не разобран"
    for code in sorted(codes):
        assert words.inspect_why(code) and words.inspect_why(code, terminal=True), code


def test_words_by_input_and_versions():
    assert "🔐" in words.inspect_why("no_phrase") and "🔐" not in words.inspect_why("no_phrase", terminal=True)
    assert "sudo awg-bot restore" in words.inspect_why("other_admin")
    assert "4.2.0" in words.inspect_why("too_old", {"version": "4.2.0"})
    got = words.inspect_why("newer", {"version": "5.1.0", "installed": "5.0.0"})
    assert "5.1.0" in got and "5.0.0" in got
    assert words.inspect_why("launch", {"code": "timeout"}) == words.UNKNOWN_LAUNCH
    assert words.inspect_why("launch", {"code": "unavailable"}) == words.UNKNOWN_LAUNCH
    assert "ничего не изменилось" in words.inspect_why("launch", {"code": "denied", "host_why": "copy"})


class _S:
    def __init__(self, slot, case, name=""):
        self.slot, self.case, self.name, self.label = slot, case, name, ""


class _P:
    def __init__(self, line, **kw):
        self.line, self.version, self.slots = line, "5.0.0", kw.pop("slots", [])
        self.empty, self.expired_now, self.first_slot_back = False, 0, False
        self.replaced_profiles = self.replaced_devices = 0
        self.host_copy = self.host_cur = "vpn.example.org"
        for k, v in kw.items():
            setattr(self, k, v)


@pytest.mark.parametrize("plan, wanted", [
    (_P("same"), ["Вернутся", "Не откатятся"]),
    (_P("clean"), ["🆕", "ключ сервера", "подсеть пользователей"]),
    (_P("foreign", replaced_profiles=3, replaced_devices=5), ["профили (3)", "устройства (5)", "потеряют доступ",
                                                                "Шлюзы этого сервера останутся"]),
    (_P("unreadable", slots=[_S(1, "same", "gw-a")], first_slot_back=True), ["не читается", "«gw-a»", "сними"]),
    (_P("clean", expired_now=2), ["(2)", "истёкшими"]),
    (_P("clean", empty=True, slots=[_S(1, "restored", "gw-a")]), ["вернутся", "vpn.example.org"]),
    (_P("same", host_copy="old.example.org"), ["old.example.org", "перевыпущенным конфигом"]),
], ids=["same", "clean", "foreign", "unreadable", "expired", "empty", "address"])
def test_the_plan_says_what_happens(plan, wanted):
    text = "\n\n".join(words.plan_lines(plan, "01.11.26 12:00 (UTC+3)"))
    for w in wanted:
        assert w in text, (w, text)
    assert "0" not in text.replace("01.11.26 12:00", "").replace("5.0.0", "").replace("UTC+3", "")


def test_names_go_through_quote():
    plan = _P("same", slots=[_S(1, "same", "gw\x1b[31m")])
    text = "\n".join(words.plan_lines(plan, "x", quote=lambda v: v.replace("\x1b", "?")))
    assert "\x1b" not in text
