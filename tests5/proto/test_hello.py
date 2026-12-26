"""Привет (proto/hello.py): версия, отпечаток поставки, часть клиента,
возможности набора роли.

Цена ошибки: отпечаток, не меняющийся от правки кода, — бот прежней поставки,
говорящий с агентом новой после половины обновления; отпечаток, зависящий от
порядка обхода каталога или от `__pycache__`, — части одной установки,
отказывающие друг другу; клиент класса `bot`, назвавшийся `cli`, — права
терминала у адаптера Telegram.
"""
import functools
import shutil

import pytest

from awgbot.proto import hello
from awgbot.proto.dispatch import Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.hello import Greeter, Welcome, fingerprint
from awgbot.proto.transport.inproc import InProc
from tests5.proto._kit import PARTS, make_dispatcher

pytestmark = pytest.mark.unit


def _pkg(root):
    (root / "sub").mkdir(parents=True)
    (root / "__init__.py").write_text("x = 1\n")
    (root / "sub" / "m.py").write_text("y = 2\n")
    (root / "owners.toml").write_text("# пусто\n")
    return root


def _fresh(path):
    fingerprint.cache_clear()
    return fingerprint(path)


def test_fingerprint_is_deterministic_and_hex(tmp_path):
    a = _pkg(tmp_path / "a")
    b = tmp_path / "b"
    shutil.copytree(a, b)
    fa, fb = _fresh(a), _fresh(b)
    assert fa == fb, "две копии одной поставки дали разные отпечатки"
    assert len(fa) == 64 and int(fa, 16) >= 0


@pytest.mark.parametrize("change", ["edit_py", "edit_toml", "add_py", "rename_py", "remove_py"])
def test_fingerprint_changes_with_package_code(tmp_path, change):
    """Любая правка кода или реестра — другой отпечаток: часть от прежней поставки
    узнаётся при привете."""
    root = _pkg(tmp_path / "p")
    before = _fresh(root)
    if change == "edit_py":
        (root / "sub" / "m.py").write_text("y = 3\n")
    elif change == "edit_toml":
        (root / "owners.toml").write_text("# другое\n")
    elif change == "add_py":
        (root / "new.py").write_text("")
    elif change == "rename_py":
        (root / "sub" / "m.py").rename(root / "sub" / "n.py")
    else:
        (root / "sub" / "m.py").unlink()
    assert _fresh(root) != before


@pytest.mark.parametrize("junk", ["__pycache__/m.cpython-312.pyc", "__pycache__/x.py", "notes.txt", "data.json"])
def test_fingerprint_ignores_caches_and_non_code(tmp_path, junk):
    """Кэш байткода и не-код не влияют: на хосте `__pycache__` у частей разный."""
    root = _pkg(tmp_path / "p")
    before = _fresh(root)
    path = root / junk
    path.parent.mkdir(exist_ok=True)
    path.write_text("whatever")
    assert _fresh(root) == before


def test_fingerprint_is_cached_for_the_process(tmp_path):
    """Отпечаток считается раз на процесс — это отпечаток загруженного кода, а не
    файлов, которые обновление подменило под живым процессом."""
    root = _pkg(tmp_path / "p")
    before = _fresh(root)
    (root / "sub" / "m.py").write_text("y = 9\n")
    assert fingerprint(root) == before
    fingerprint.cache_clear()


def test_request_params_default_to_own_version_and_build():
    p = hello.request_params("bot", role="main", adapter="telegram")
    assert p == {"v": hello.version(), "build": fingerprint(), "part": "bot", "role": "main", "adapter": "telegram"}


def _greet(g, client="bot", **params):
    s = Session(client)
    w = g.greet(s, hello.request_params(**{"part": "bot", **params}))
    return s, w


def test_greet_marks_the_session_and_answers_with_caps():
    g = Greeter("agent", parts=PARTS, caps=("reserve", "slots"))
    s, w = _greet(g, role="main", adapter="telegram")
    assert w == Welcome(hello.version(), fingerprint(), "agent", ("reserve", "slots"))
    assert (s.greeted, s.part, s.role, s.adapter) == (True, "bot", "main", "telegram")
    assert hello.welcome_of(g.encode(w)) == w


@pytest.mark.parametrize("field", ["v", "build"])
def test_version_or_build_mismatch_is_version(field):
    """Версия или отпечаток разошлись — `version`, сессия не открыта; в отказе —
    версия и начало отпечатка исполнителя, чтобы журнал клиента показал, с кем."""
    g = Greeter("agent", parts=PARTS, v="9.9.9", build="f" * 64)
    other = {"v": "9.9.9", "build": "f" * 64, field: "1.0.0" if field == "v" else "0" * 64}
    s = Session("bot")
    with pytest.raises(ApiError) as ei:
        g.greet(s, hello.request_params("bot", **other))
    assert ei.value.name == "version" and ei.value.data == {"v": "9.9.9", "build": "f" * 12}
    assert not s.greeted


def test_part_must_match_the_client_class():
    """Класс задаёт транспорт, часть называет клиент: назвать чужую — `denied`."""
    g = Greeter("agent", parts={"bot": frozenset({"bot"}), "cli": frozenset({"cli"})})
    s = Session("bot")
    with pytest.raises(ApiError) as ei:
        g.greet(s, hello.request_params("cli"))
    assert ei.value.name == "denied" and ei.value.data == {"why": "part"} and not s.greeted
    with pytest.raises(ApiError) as ei:
        g.greet(Session("guest"), hello.request_params("guest"))        # класса нет в таблице
    assert ei.value.name == "denied", "класс без записи в таблице частей представился"
    s, _ = _greet(g)
    assert s.greeted


def test_hello_params_are_checked_by_the_codec():
    g = Greeter("agent", parts=PARTS)
    for bad in [{"v": "1", "build": "b"}, {**hello.request_params("bot"), "x": 1}, {**hello.request_params("bot"), "v": 5}]:
        with pytest.raises(ApiError) as ei:
            g.greet(Session("bot"), bad)
        assert ei.value.name == "invalid"


def test_hello_through_the_dispatcher_returns_welcome_on_the_wire():
    d, _ = make_dispatcher()
    s = Session("bot")
    resp, _ = d.handle(s, Request("hello", hello.request_params("bot"), Meta(), 0))
    assert resp.error is None
    w = hello.welcome_of(resp.result)
    assert w.part == "agent" and w.caps == ("reserve", "slots") and s.greeted


def test_welcome_from_wire_is_strict():
    with pytest.raises(ApiError):
        hello.welcome_of({"v": "1", "build": "b", "part": "agent", "caps": [], "extra": 1})


def test_parts_table_is_required():
    """Без таблицы частей привет не собрать: «не проверять часть» больше не умолчание."""
    with pytest.raises(TypeError):
        Greeter("agent")


def test_second_hello_on_the_session_is_denied():
    """Привет — один на соединение: второй не переименует часть уже открытой сессии."""
    g = Greeter("agent", parts={"bot": frozenset({"bot", "agent"})})
    s, _ = _greet(g)
    with pytest.raises(ApiError) as ei:
        g.greet(s, hello.request_params("agent"))
    assert ei.value.name == "denied" and s.part == "bot"


@pytest.mark.parametrize("field,value", [("role", "r" * 33), ("adapter", "a" * 33), ("role", "Main"),
                                         ("adapter", "tele gram"), ("role", "1main"), ("adapter", "x;rm")])
def test_role_and_adapter_are_short_words(field, value):
    g = Greeter("agent", parts=PARTS)
    s = Session("bot")
    with pytest.raises(ApiError) as ei:
        g.greet(s, hello.request_params("bot", **{field: value}))
    assert ei.value.name == "invalid" and not s.greeted


def test_role_and_adapter_good_words():
    g = Greeter("agent", parts=PARTS)
    s, _ = _greet(g, role="main-2", adapter="tele_gram")
    assert (s.role, s.adapter) == ("main-2", "tele_gram")
    s, _ = _greet(g, role="r" * 32)
    assert s.role == "r" * 32


def test_hello_as_notification_has_no_answer_and_no_effect():
    d, _ = make_dispatcher()
    s = Session("bot")
    resp, _ = d.handle(s, Request("hello", hello.request_params("bot"), Meta(), None))
    assert resp is None and not s.greeted, "привет извещением открыл сессию"


def test_hello_in_a_batch_is_frame_for_every_id():
    d, api = make_dispatcher()
    s = Session("bot")
    out = d.handle_batch(s, [Request("hello", hello.request_params("bot"), Meta(), 1),
                             Request("items.echo", {"n": 1}, Meta(actor="telegram:1"), 2)])
    assert [(r.id, r.error.name) for r in out] == [(1, "frame"), (2, "frame")]
    assert not s.greeted


@pytest.fixture
def frozen_fp(tmp_path, monkeypatch):
    """Отпечаток над временным пакетом с кэшем, как у настоящего: правку файла
    после сборки видно только, если кто-то посчитал отпечаток заново."""
    root = _pkg(tmp_path / "p")
    raw = fingerprint.__wrapped__
    cached = functools.lru_cache(maxsize=4)(lambda package=root: raw(package))
    monkeypatch.setattr(hello, "fingerprint", cached)
    before = raw(root)
    return root, before


def test_greeter_takes_the_fingerprint_at_build(frozen_fp):
    root, before = frozen_fp
    g = Greeter("agent", parts=PARTS)
    (root / "sub" / "m.py").write_text("y = 42\n")                   # подмена кода под работающим процессом
    _, w = _greet(g, build=before)
    assert w.build == before


def test_inproc_client_takes_the_fingerprint_at_build(frozen_fp):
    """Клиент снимает отпечаток при сборке: обновление, подменившее файлы до его
    первого привета, не превращает его в «другую поставку»."""
    root, before = frozen_fp
    d, _ = make_dispatcher(greeter=Greeter("agent", parts=PARTS, build=before))
    ip = InProc(d, client="bot", part="bot", via="agent")
    (root / "sub" / "m.py").write_text("y = 42\n")
    assert ip.hello().build == before
