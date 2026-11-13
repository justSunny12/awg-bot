"""Служба хоста: адаптер части бота (`unit.adapter_put`, `adapter_settle`, `adapter_off`) —
файл окружения юнита части бота с токеном и сам юнит, по слову агента.

Хост — подставной (`FakeHost`, файлы в памяти, `systemctl` — его ответы); вызовы
провода — через диспетчер core тем классом клиента, который назван. Переименование
внутри каталога (`Host.rename`) проверяется и на настоящих файлах.

Цена ошибки:
- значение не по форме дошло до файла окружения — перевод строки или кавычка дописывают
  юниту части бота свои переменные, которые systemd исполнит от root на каждом старте;
- токен в данных отказа или в журнале службы хоста — он виден всякому, кто читает журнал;
- root прочёл прежний файл по ссылке, подложенной пользователем части бота, — содержимое
  чужого файла хоста уходит в его каталог; записал по ссылке — переписал файл хоста;
- второе включение до итога отложило ещё не проверенный токен — отказ итога возвращает
  нерабочий токен вместо последнего принятого;
- отказ включения оставил новый файл без прежнего — бот не поднимается ни на новом, ни на
  прежнем токене;
- повтор итога выключил работающий адаптер;
- операции открыты гостю, процессу открытия резерва или терминалу.
"""
from __future__ import annotations

import logging
import os
import re
import tempfile

import pytest

from awgbot.common import conflayout, timeouts
from awgbot.common.gwchan import id1
from awgbot.core.os.host import Done, LinuxHost
from awgbot.core.unit import adapter as A
from awgbot.core.unit import api as unit_api
from awgbot.core.unit import ops as U
from awgbot.core.unit.adapter import Adapters
from awgbot.core.unit.model import SECRET_MAX, AdapterPut
from awgbot.core.unit.ops import Units
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Fd
from tests.corekit import FakeHost, File, core_over

pytestmark = pytest.mark.unit

TOKEN = "123456789:DUMMY_" + "a" * 24
TOKEN2 = "987654321:DUMMY-" + "b" * 24
OLD = b"BOT_TOKEN=111111111:DUMMY_old_token_value_0\n"
ENV = f"{A.BOT_DIR}/{A.ENV_NAME}"
PREV = f"{A.BOT_DIR}/{A.PREV}"
NONE = f"{A.BOT_DIR}/{A.NONE}"
UNIT = "awg-bot.service"
ENABLE = ("systemctl", "enable", UNIT)
RESTART = ("systemctl", "--no-block", "restart", UNIT)      # юнит, где живёт сам агент: без ожидания
STOP = ("systemctl", "--no-block", "stop", UNIT)
DISABLE = ("systemctl", "disable", UNIT)
IDS = (1234, 4321)
HOST_TIMEOUT = ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""})   # как у LinuxHost


class Host(FakeHost):
    """Подставной хост, который помнит чтения файлов: содержимое каталога части бота
    служба хоста не читает никогда."""

    def __init__(self):
        super().__init__()
        self.reads: list[str] = []

    def read(self, path, *, limit=1 << 20):
        self.reads.append(path)
        return super().read(path, limit=limit)

    def open(self, path):
        self.reads.append(path)
        return super().open(path)


def _fd(data: bytes) -> int:
    """Дескриптор безымянного файла с `data`: отдаётся вызову целиком (он его закрывает)."""
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.flush()
        return os.dup(f.fileno())


def _units(ids=lambda: IDS):
    host = Host()
    return host, Units(host, bot_ids=ids)


def _old(host):
    host.files[ENV] = File(OLD, 0o600)


def _body(token: str) -> bytes:
    return f"BOT_TOKEN={token}\n".encode()


def _steps(host):
    return [(e.kind, e.argv or e.path) for e in host.events]


def _closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return True
    os.close(fd)
    return False


# ── договор, классы, реестр ─────────────────────────────────────────────────

def test_the_adapter_operations_are_acts_of_the_script_class():
    """Остановка юнита с ожиданием — до полутора минут сверх включения: в классе действия
    (минута) ответ не дождался бы конца."""
    ops = ops_of(unit_api.Api, "unit")
    names = ("adapter_put", "adapter_settle", "adapter_off")
    assert {n: kind_of(ops[n]) for n in names} == dict.fromkeys(names, "act")
    assert {time_ms(ops[n]) for n in names} == {timeouts.CLASS_MS["script"]}


@pytest.mark.parametrize("cls", ["guest", "open", "cli"])
def test_the_adapter_is_the_agents_only(cls):
    host = Host()
    ip = InProc(core_over(host).dispatcher, client=cls, part=cls, via="core")
    ip.hello()
    for op in ("unit.adapter_put", "unit.adapter_settle", "unit.adapter_off"):
        with pytest.raises(RemoteError) as ei:
            ip.call(op, {"adapter": "telegram", "accepted": False})
        assert ei.value.name == "unknown_op", (cls, op)
    assert host.events == []


def test_the_file_is_registered_to_the_unit_module_and_read_by_the_bot():
    from awgbot.proto import owners
    rec = owners.load().find("conf", "bot/bot.env")
    assert rec is not None and rec.owner == "core.unit" and rec.reads == ("bot",)
    # тот же файл, куда раскладка настроек переносит токен из прежнего файла окружения
    assert conflayout.place(conflayout.ENV, A.ENV_KEY) == ("bot/bot.env", A.ENV_KEY)
    assert ENV.endswith("/bot/bot.env") and A.ADAPTER_UNITS == {"telegram": UNIT}


def test_the_whole_cycle_over_the_wire():
    host = Host()
    ip = InProc(core_over(host).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    api = remote(unit_api.Api, "unit", ip)
    with tempfile.TemporaryFile() as f:
        f.write(TOKEN.encode())
        f.flush()
        assert api.adapter_put("telegram", Fd(f.fileno())) == AdapterPut(False)
    assert host.files[ENV].data == _body(TOKEN)
    assert api.adapter_settle("telegram", True) == "kept"
    assert api.adapter_settle("telegram", True) == "idle"
    assert api.adapter_off("telegram") is True and ENV not in host.files


def test_an_adapter_off_the_list_is_refused_on_the_wire_and_by_the_module():
    host, units = _units()
    ip = InProc(core_over(host).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    with pytest.raises(RemoteError) as ei:
        ip.call("unit.adapter_off", {"adapter": "slack"})
    assert ei.value.name == "invalid"
    with pytest.raises(ApiError) as ei2:
        units.adapter_off("slack")                                           # type: ignore[arg-type]
    assert (ei2.value.name, ei2.value.data.get("why")) == ("invalid", "unknown")
    assert host.events == []


# ── форма токена ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", [TOKEN, " " + TOKEN + "\n", "12345:" + "A" * 20, "1234567890:" + "_-" * 20])
def test_a_token_of_the_server_form_is_taken(raw):
    assert A.read_token(_fd(raw.encode())) == raw.strip()


@pytest.mark.parametrize("raw", [
    b"", b"1234:" + b"A" * 20, b"12345:" + b"A" * 19, b"12345" + b"A" * 20, b"12345:" + b"A" * 10 + b" " + b"A" * 10,
    b"12345:" + b"A" * 20 + b"\nEXTRA=1", b"12345:" + b"A" * 20 + b'"', b"12345:" + b"A" * 20 + b";",
    "١٢٣٤٥:".encode() + b"A" * 20, b"12345:" + "Ä".encode() * 20, b"\xff" * 30,
], ids=["empty", "short-id", "short-body", "no-colon", "space", "newline", "quote", "semicolon", "arabic-digits",
        "non-ascii", "binary"])
def test_a_token_off_the_form_is_refused_without_the_value(raw):
    with pytest.raises(ApiError) as ei:
        A.read_token(_fd(raw))
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "secret", "why": "shape"})


def test_the_form_is_the_one_the_server_checks():
    """Та же форма, что сервер проверяет у токена бота шлюза (канал, `id1`): что принимает
    одна сторона, принимает и другая."""
    samples = [TOKEN, "12345:" + "A" * 20, "1234:" + "A" * 20, "12345:" + "A" * 19, "12345:" + "A" * 19 + "!",
               "x12345:" + "A" * 20, "12345:" + "A" * 20 + "\n"]
    for s in samples:
        assert (A.TOKEN.fullmatch(s) is not None) == (id1._TOKEN.match(s) is not None), repr(s)
        assert (A.TOKEN.fullmatch(s) is not None) == bool(re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", s)), repr(s)


def test_a_token_longer_than_the_limit_or_not_a_file_is_refused():
    with pytest.raises(ApiError) as ei:
        A.read_token(_fd(b"1" * (SECRET_MAX - 25) + b":" + b"A" * 25))
    assert ei.value.name == "limit"
    r, w = os.pipe()
    os.write(w, TOKEN.encode())
    os.close(w)
    try:
        with pytest.raises(ApiError) as ei:
            A.read_token(r)
        assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "fd_kind")
    finally:
        os.close(r)


@pytest.mark.parametrize("raw", [TOKEN.encode(), b"bad"], ids=["taken", "refused"])
def test_the_descriptor_is_closed_whatever_the_outcome(raw):
    _host, units = _units()
    fd = _fd(raw)
    try:
        units.adapter_put("telegram", Fd(fd))
    except ApiError:
        pass
    assert _closed(fd)


def test_a_refused_token_touches_nothing():
    host, units = _units()
    _old(host)
    with pytest.raises(ApiError):
        units.adapter_put("telegram", Fd(_fd(b"12345:" + b"A" * 20 + b"\nX=1")))
    assert host.events == [] and host.files[ENV].data == OLD


# ── включение ───────────────────────────────────────────────────────────────

def test_the_first_put_lays_the_file_marks_no_previous_and_restarts_the_unit():
    host, units = _units()
    assert units.adapter_put("telegram", Fd(_fd(TOKEN.encode()))) == AdapterPut(False)
    assert _steps(host) == [("mkdir", A.BOT_DIR), ("place", NONE), ("place", ENV), ("run", ENABLE), ("run", RESTART)]
    assert host.events[0].mode == 0o700
    assert host.files[ENV] == File(_body(TOKEN), 0o600) and host.owners[ENV] == IDS[0]
    assert host.events[2].owner == IDS and host.events[1].owner == IDS


def test_without_the_bot_user_the_file_stays_roots():
    host, units = _units(ids=lambda: None)
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    assert [e.owner for e in host.events if e.kind == "place"] == [None, None] and ENV not in host.owners


def test_the_bot_user_is_looked_up_by_name(monkeypatch):
    class Pw:
        pw_uid, pw_gid = 990, 991

    monkeypatch.setattr(A.pwd, "getpwnam", lambda name: Pw() if name == A.BOT_USER else (_ for _ in ()).throw(KeyError))
    assert A.bot_ids() == (990, 991)
    monkeypatch.setattr(A.pwd, "getpwnam", lambda name: (_ for _ in ()).throw(KeyError(name)))
    assert A.bot_ids() is None


def test_the_previous_file_is_put_aside_unread():
    host, units = _units()
    _old(host)
    assert units.adapter_put("telegram", Fd(_fd(TOKEN.encode()))) == AdapterPut(True)
    assert ("rename", ENV) in _steps(host) and host.events[1].to == PREV
    assert host.files[PREV].data == OLD and host.files[ENV].data == _body(TOKEN)
    assert NONE not in host.files
    assert not [p for p in host.reads if p.startswith(A.BOT_DIR)], host.reads


def test_a_second_put_before_the_verdict_keeps_the_last_accepted_aside():
    host, units = _units()
    _old(host)
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    assert units.adapter_put("telegram", Fd(_fd(TOKEN2.encode()))) == AdapterPut(True)
    assert host.files[PREV].data == OLD and host.files[ENV].data == _body(TOKEN2)
    assert units.adapter_settle("telegram", False) == "restored"
    assert host.files[ENV].data == OLD and PREV not in host.files


def test_a_second_put_after_a_first_without_previous_still_turns_off_on_refusal():
    host, units = _units()
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    assert units.adapter_put("telegram", Fd(_fd(TOKEN2.encode()))) == AdapterPut(False)
    assert units.adapter_settle("telegram", False) == "off"
    assert not {ENV, PREV, NONE} & set(host.files)


@pytest.mark.parametrize("old", [True, False], ids=["previous", "none"])
@pytest.mark.parametrize("fail", [ENABLE, RESTART], ids=["enable", "restart"])
def test_a_refused_enable_or_restart_puts_back_what_was_aside(old, fail):
    host, units = _units()
    if old:
        _old(host)
    host.on(fail, Done(1, "", "Unit awg-bot.service not found."))
    with pytest.raises(ApiError) as ei:
        units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", fail[-2])
    assert not {PREV, NONE} & set(host.files)
    assert (host.files[ENV].data == OLD) if old else (ENV not in host.files)
    if fail == ENABLE:
        assert RESTART not in host.commands()


def test_a_restart_that_outlives_its_term_keeps_the_files_for_the_verdict():
    """Юнит без очереди (не тот, где живёт агент): перезапуск ещё идёт — откатывать файлы
    поверх нельзя, итог за агентом."""
    host = Host()
    _old(host)

    def restart(unit):
        raise ApiError("timeout", {"cmd": "systemctl", "seconds": 90})

    ad = Adapters(host, restart=restart, no_wait=(), queue_s=20.0, wait_s=90.0, ids=lambda: None)
    with pytest.raises(ApiError) as ei:
        ad.put("telegram", _fd(TOKEN.encode()))
    assert ei.value.name == "timeout"
    assert host.files[PREV].data == OLD and host.files[ENV].data == _body(TOKEN)


def test_a_link_on_the_directory_is_refused_and_nothing_is_written():
    host, units = _units()
    host.links[A.BOT_DIR] = "/root"
    with pytest.raises(ApiError) as ei:
        units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    assert (ei.value.name, ei.value.data) == ("failed", {"why": "write", "os": "ELOOP"})
    assert not [e for e in host.events if e.kind in ("place", "write", "rename", "run")]


def test_a_link_in_place_of_the_file_moves_aside_as_a_link_and_never_comes_back():
    host, units = _units()
    host.files["/etc/shadow"] = File(b"root:secret\n", 0o600)
    host.files[ENV] = File(b"", 0o777)
    host.links[ENV] = "/etc/shadow"
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    assert host.links == {PREV: "/etc/shadow"} and host.files["/etc/shadow"].data == b"root:secret\n"
    assert host.files[ENV].data == _body(TOKEN) and not host.reads
    with pytest.raises(ApiError) as ei:
        units.adapter_settle("telegram", False)
    assert (ei.value.name, ei.value.data) == ("failed", {"why": "prev"})
    assert host.files[ENV].data == _body(TOKEN) and PREV in host.links and host.commands().count(RESTART) == 1


# ── итог ────────────────────────────────────────────────────────────────────

def test_an_accepted_token_drops_what_was_aside_and_touches_no_unit():
    host, units = _units()
    _old(host)
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    before = len(host.commands())
    assert units.adapter_settle("telegram", True) == "kept"
    assert not {PREV, NONE} & set(host.files) and host.files[ENV].data == _body(TOKEN)
    assert len(host.commands()) == before


def test_a_refused_token_brings_the_previous_back_and_restarts():
    host, units = _units()
    _old(host)
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    host.events.clear()
    assert units.adapter_settle("telegram", False) == "restored"
    assert _steps(host) == [("rename", PREV), ("remove", NONE), ("run", RESTART)]
    assert host.files[ENV].data == OLD and not {PREV, NONE} & set(host.files)


def test_a_refused_token_without_previous_turns_the_adapter_off():
    host, units = _units()
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    host.events.clear()
    assert units.adapter_settle("telegram", False) == "off"
    assert [e.argv for e in host.events if e.kind == "run"] == [STOP, DISABLE]
    assert not {ENV, PREV, NONE} & set(host.files)


@pytest.mark.parametrize("accepted", [True, False])
def test_a_verdict_nobody_waits_for_touches_nothing(accepted):
    """Повтор итога после обрыва связи не выключает работающий адаптер."""
    host, units = _units()
    _old(host)
    assert units.adapter_settle("telegram", accepted) == "idle"
    assert host.events == [] and host.files[ENV].data == OLD


def test_a_refused_restart_after_bringing_back_leaves_the_previous_in_place():
    host, units = _units()
    _old(host)
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    host.on(RESTART, Done(1, "", "Job failed"))
    with pytest.raises(ApiError) as ei:
        units.adapter_settle("telegram", False)
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "restart")
    assert host.files[ENV].data == OLD and units.adapter_settle("telegram", False) == "idle"


def test_a_refused_stop_on_refusal_keeps_the_wait_for_a_retry():
    host, units = _units()
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    host.on(STOP, Done(1, "", "Failed to stop"))
    with pytest.raises(ApiError) as ei:
        units.adapter_settle("telegram", False)
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "stop")
    assert {ENV, NONE} <= set(host.files)
    host.on(STOP, Done(0, "", ""))
    assert units.adapter_settle("telegram", False) == "off"


# ── выключение ──────────────────────────────────────────────────────────────

def test_off_stops_disables_and_removes_the_file_and_what_was_aside():
    host, units = _units()
    _old(host)
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    host.events.clear()
    assert units.adapter_off("telegram") is True
    assert [e.argv for e in host.events if e.kind == "run"] == [STOP, DISABLE]
    assert not {ENV, PREV, NONE} & set(host.files)


def test_off_without_a_file_still_stops_and_disables():
    host, units = _units()
    assert units.adapter_off("telegram") is False
    assert host.commands() == [STOP, DISABLE]


@pytest.mark.parametrize("fail", [STOP, DISABLE], ids=["stop", "disable"])
def test_a_refused_stop_or_disable_keeps_the_file(fail):
    host, units = _units()
    _old(host)
    host.on(fail, Done(1, "", "boom"))
    with pytest.raises(ApiError) as ei:
        units.adapter_off("telegram")
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", fail[-2])
    assert host.files[ENV].data == OLD


def test_a_waiting_stop_of_another_unit_and_its_term():
    """Юнит не из очереди без ожидания останавливается с ожиданием итога; не уложился —
    `timeout` (юнит ещё останавливается), файлы как есть."""
    host = Host()
    _old(host)
    ad = Adapters(host, restart=lambda unit: None, no_wait=(), queue_s=20.0, wait_s=90.0, ids=lambda: None)
    assert ad.off("telegram") is True
    stop = next(e for e in host.events if e.kind == "run")
    assert (stop.argv, stop.timeout) == (("systemctl", "stop", UNIT), 90.0)
    _old(host)
    host.on(("systemctl", "stop"), HOST_TIMEOUT)
    with pytest.raises(ApiError) as ei:
        ad.off("telegram")
    assert ei.value.name == "timeout" and host.files[ENV].data == OLD


def test_the_queue_rule_is_the_one_restart_uses():
    """Юнит адаптера останавливается без ожидания ровно тогда, когда без ожидания
    его перезапускает `unit.restart`: одно правило на оба приказа."""
    assert UNIT in U.NO_WAIT
    host, units = _units()
    units.adapter_off("telegram")
    units.restart(UNIT)
    assert host.commands() == [STOP, DISABLE, RESTART]
    assert {e.timeout for e in host.events if e.argv in (STOP, RESTART)} == {U.QUEUE_S}


# ── токен не уходит в журнал и в отказы ─────────────────────────────────────

def test_the_token_never_reaches_the_log_or_a_refusal(caplog):
    caplog.set_level(logging.DEBUG)
    host, units = _units()
    _old(host)
    refusals = []
    host.on(RESTART, Done(1, "", "Job failed"))
    for step in (lambda: units.adapter_put("telegram", Fd(_fd(TOKEN.encode() + b"!"))),
                 lambda: units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))):
        with pytest.raises(ApiError) as ei:
            step()
        refusals.append(repr(ei.value.data))
    host.on(RESTART, Done(0, "", ""))
    units.adapter_put("telegram", Fd(_fd(TOKEN.encode())))
    units.adapter_settle("telegram", False)
    units.adapter_off("telegram")
    text = caplog.text + "".join(str(r.args) for r in caplog.records) + "".join(refusals)
    assert TOKEN not in text and TOKEN.split(":", 1)[1] not in text


# ── переименование в каталоге на настоящих файлах ──────────────────────────

@pytest.fixture()
def tree(tmp_path):
    bot = tmp_path / "bot"
    bot.mkdir()
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "secret").write_bytes(b"host")
    return bot, victim


def test_rename_moves_a_file_within_the_directory(tree):
    bot, _victim = tree
    (bot / "bot.env").write_bytes(b"x")
    (bot / "bot.env.prev").write_bytes(b"old")
    assert LinuxHost().rename(str(bot), "bot.env", "bot.env.prev") is True
    assert sorted(p.name for p in bot.iterdir()) == ["bot.env.prev"] and (bot / "bot.env.prev").read_bytes() == b"x"
    assert LinuxHost().rename(str(bot), "bot.env", "bot.env.prev") is False


def test_rename_moves_a_link_as_a_link_and_leaves_its_target_alone(tree):
    bot, victim = tree
    (bot / "bot.env").symlink_to(victim / "secret")
    assert LinuxHost().rename(str(bot), "bot.env", "bot.env.prev") is True
    assert (bot / "bot.env.prev").is_symlink() and os.readlink(bot / "bot.env.prev") == str(victim / "secret")
    assert (victim / "secret").read_bytes() == b"host" and sorted(p.name for p in victim.iterdir()) == ["secret"]


def test_rename_refuses_a_link_on_the_directory_path(tree):
    bot, victim = tree
    (victim / "bot.env").write_bytes(b"v")
    (bot / "sub").symlink_to(victim)
    with pytest.raises(OSError):
        LinuxHost().rename(str(bot / "sub"), "bot.env", "bot.env.prev")
    assert sorted(p.name for p in victim.iterdir()) == ["bot.env", "secret"]


@pytest.mark.parametrize("name, to", [("a/b", "c"), ("a", "../c"), ("", "c"), ("a", ".."), ("a", "c\0")])
@pytest.mark.parametrize("make", [LinuxHost, FakeHost], ids=["linux", "fake"])
def test_rename_takes_only_single_names(tree, make, name, to):
    bot, _victim = tree
    with pytest.raises(ValueError):
        make().rename(str(bot), name, to)
