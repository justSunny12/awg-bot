"""Процесс core (core/main.py): окружение юнита, подъём над хостом, остановка.

Цена ошибки: негодный путь сокета или uid агента, принятый молча, — сокет root
не там, где его ждёт агент, или команды root от чужого пользователя. Старт,
который падает из-за того, что набор блокировок не встал, — core не слушает
вовсе, и агент не может ничего: ни поставить блокировки, ни узнать о сбое.
Каталог принятого состояния, открытый остальным, — список блокировок читает
и правит кто угодно на хосте. Сокет, не снятый при остановке, — следующий
старт спотыкается о чужой файл.
"""
import asyncio
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from awgbot.core import main as core_main
from awgbot.core import tick
from awgbot.core.os import host as host_mod
from awgbot.proto.transport.sync import SyncClient
from tests.corekit import hostless_core_argv
from tests.protokit import sock_dir

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


# ── окружение ────────────────────────────────────────────────────────────────
def test_settings_defaults():
    assert core_main.settings({}) == core_main.Settings(
        sock="/run/awg-core/core.sock", state=Path("/var/lib/awg-core"), scripts="/opt/awg-bot/install/",
        awg_dir="/etc/amnezia/amneziawg", agent_uid=0, sock_gid=None)


def test_settings_take_every_value_from_the_environment():
    got = core_main.settings({"AWG_CORE_SOCK": "/run/x/c.sock", "AWG_CORE_STATE": "/srv/core",
                              "AWG_CORE_SCRIPTS": "/opt/b/install/", "AWG_CORE_AGENT_UID": "991",
                              "AWG_CORE_SOCK_GID": "992", "AWG_CORE_AWG_DIR": "/srv/awg"})
    assert got == core_main.Settings(sock="/run/x/c.sock", state=Path("/srv/core"), scripts="/opt/b/install/",
                                     awg_dir="/srv/awg", agent_uid=991, sock_gid=992), got


def test_scripts_folder_gets_a_trailing_slash():
    assert core_main.settings({"AWG_CORE_SCRIPTS": "/opt/b/install"}).scripts == "/opt/b/install/"


def test_other_variables_are_not_read():
    assert core_main.settings({"AWG_BOT_CONF_DIR": "x", "ADMIN_ID": "y"}) == core_main.settings({})


@pytest.mark.parametrize("key", ["AWG_CORE_SOCK", "AWG_CORE_STATE", "AWG_CORE_SCRIPTS", "AWG_CORE_AWG_DIR"])
@pytest.mark.parametrize("value", ["run/core.sock", "./core.sock", "/run/../etc/core.sock", "/run/a/../core.sock",
                                   "/run/a\0b", "", "/run//core.sock", "/run/./core.sock"])
def test_bad_paths_are_value_error(key, value):
    with pytest.raises(ValueError):
        core_main.settings({key: value})


@pytest.mark.parametrize("key", ["AWG_CORE_AGENT_UID", "AWG_CORE_SOCK_GID"])
@pytest.mark.parametrize("value", ["x", "-1", "+1", "12345678901", "١٢", "²", "1.0", "", " 1", "0x10"])
def test_bad_numbers_are_value_error(key, value):
    with pytest.raises(ValueError):
        core_main.settings({key: value})


def test_ten_digit_uid_is_accepted():
    assert core_main.settings({"AWG_CORE_AGENT_UID": "4294967294"}).agent_uid == 4294967294


# ── serve на временных каталогах ─────────────────────────────────────────────
async def _until(cond, deadline=10.0):
    end = time.monotonic() + deadline
    while not cond():
        assert time.monotonic() < end, "условие не наступило в срок"
        await asyncio.sleep(0.01)


@pytest.fixture
def no_programs(tmp_path, monkeypatch):
    """Настоящий хост, но программ `nft` и `iptables` на нём нет: системный путь
    поиска указывает в пустой каталог (хост тестов не трогается, даже если
    тесты идут от root на машине с nft)."""
    empty = tmp_path / "bin"
    empty.mkdir()
    monkeypatch.setattr(host_mod, "PATH_ENV", str(empty))


async def test_serve_starts_without_nft_answers_and_stops_cleanly(tmp_path, no_programs, caplog):
    """Принятый список лежит заранее, `nft` нет: восстановление — запись в
    журнал, core всё равно слушает и отдаёт принятое; остановка снимает сокет
    и такт."""
    state = tmp_path / "state"
    (state / "desired").mkdir(parents=True, mode=0o755)
    os.chmod(state / "desired", 0o755)
    (state / "desired" / "fw.drop.json").write_text('{"body":["10.8.1.9","10.8.1.7"],"gen":3}')
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=state, scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        with caplog.at_level(logging.INFO, logger="awgbot.core"):
            task = asyncio.ensure_future(core_main.serve(conf, stop))
            await _until(lambda: os.path.exists(path) or task.done())
            assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
            c = SyncClient(path, part="agent", via="core")
            try:
                wire, _ = await asyncio.to_thread(c.call, "fw.drop_get", {})
            finally:
                c.close()
            assert wire == {"gen": 3, "addrs": ["10.8.1.7", "10.8.1.9"]}, wire
            stop.set()
            await asyncio.wait_for(task, 10)
        assert not os.path.exists(path), "сокет не снят при остановке"
    left = [t for t in asyncio.all_tasks() if getattr(t.get_coro(), "cr_code", None) is tick.run.__code__]
    assert left == [], "задача такта пережила остановку"
    assert (state / "desired").stat().st_mode & 0o777 == 0o700, oct((state / "desired").stat().st_mode)
    failed = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(failed) == 1, f"сбой восстановления не записан: {caplog.text}"
    # отказ хоста — одной строкой с именем отказа: трасса о нём ничего не скажет
    assert failed[0].exc_info is None and "unavailable" in failed[0].getMessage(), caplog.text


async def test_unexpected_restore_failure_keeps_the_traceback_and_core_still_listens(tmp_path, no_programs,
                                                                                    caplog, monkeypatch):
    """Не отказ хоста, а ошибка в самом коде восстановления: её причина видна
    только по трассе — трасса остаётся. Core и тогда поднимается."""
    built = core_main.server.build

    def build(host, desired, **kw):
        core = built(host, desired, **kw)

        def restore():
            raise RuntimeError("ошибка в коде восстановления")

        return type(core)(core.dispatcher, restore, core.check)

    monkeypatch.setattr(core_main.server, "build", build)
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        with caplog.at_level(logging.INFO, logger="awgbot.core"):
            task = asyncio.ensure_future(core_main.serve(conf, stop))
            await _until(lambda: os.path.exists(path) or task.done())
            assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
            stop.set()
            await asyncio.wait_for(task, 10)
    failed = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(failed) == 1 and failed[0].exc_info and failed[0].exc_info[0] is RuntimeError, caplog.text


async def test_serve_creates_the_desired_folder_closed(tmp_path, no_programs):
    state = tmp_path / "fresh"
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=state, scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        await _until(lambda: os.path.exists(path) or task.done())
        stop.set()
        await asyncio.wait_for(task, 10)
    assert (state / "desired").stat().st_mode & 0o777 == 0o700
    assert list((state / "desired").iterdir()) == [], "без команд core записал принятое"


async def test_serve_reads_interface_configs_from_the_named_awg_dir(tmp_path, no_programs):
    """Каталог конфигов AWG из окружения доходит до модуля интерфейсов: core
    читает `<AWG_CORE_AWG_DIR>/<имя>.conf`. Иначе при `conf_dir`, отличном от
    умолчания, core правил бы пиров в файле, которого бот не читает (или не
    нашёл бы интерфейса вовсе), и устройства молча не подключались бы."""
    awg_dir = tmp_path / "awg"
    awg_dir.mkdir()
    peer = "A" * 43 + "="
    (awg_dir / "awg0.conf").write_text(f"[Interface]\nPrivateKey = {'B' * 43}=\n\n"
                                       f"[Peer]\nPublicKey = {peer}\nAllowedIPs = 10.8.1.7/32\n")
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(tmp_path) + "/",
                                  awg_dir=str(awg_dir), agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        await _until(lambda: os.path.exists(path) or task.done())
        assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
        c = SyncClient(path, part="agent", via="core")
        try:
            wire, _ = await asyncio.to_thread(c.call, "iface.conf_peers", {"iface": "awg0"})
        finally:
            c.close()
            stop.set()
            await asyncio.wait_for(task, 10)
    assert wire == [{"pub": peer, "ips": ["10.8.1.7/32"], "allowed": ["10.8.1.7/32"]}], \
        f"core читал не тот каталог: {wire}"


# ── процесс целиком ──────────────────────────────────────────────────────────
def _env(**kw):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AWG_BOT_", "AWG_CORE_"))}
    env.update(PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", **kw)
    return env


def _lines(text):
    return [ln for ln in text.splitlines() if ln.strip()]


@pytest.mark.parametrize("bad", [{"AWG_CORE_AGENT_UID": "-1"}, {"AWG_CORE_SOCK": "core.sock"},
                                 {"AWG_CORE_AWG_DIR": "etc/amnezia"}, {"AWG_CORE_AWG_DIR": "/etc/../amnezia"}])
def test_process_with_bad_environment_exits_2_with_one_line(tmp_path, bad):
    r = subprocess.run([sys.executable, "-m", "awgbot", "core"], cwd=tmp_path, capture_output=True, text=True,
                       timeout=60, env=_env(AWG_CORE_STATE=str(tmp_path / "st"), **bad))
    assert r.returncode == 2, f"код {r.returncode}\n{r.stderr[-2000:]}"
    assert len(_lines(r.stderr)) == 1 and "Traceback" not in r.stderr, r.stderr[-2000:]
    assert not (tmp_path / "st").exists(), "при негодном окружении core создал каталог состояния"


def test_process_without_socket_folder_exits_1_with_one_line(tmp_path):
    r = subprocess.run(hostless_core_argv(sys.executable), cwd=tmp_path, capture_output=True, text=True,
                       timeout=60, env=_env(AWG_CORE_STATE=str(tmp_path / "st"),
                                            AWG_CORE_SOCK=str(tmp_path / "нет" / "core.sock"),
                                            AWG_CORE_SCRIPTS=str(tmp_path) + "/"))
    assert r.returncode == 1, f"код {r.returncode}\n{r.stderr[-2000:]}"
    assert len(_lines(r.stderr)) == 1 and "Traceback" not in r.stderr, r.stderr[-2000:]


def test_process_starts_and_stops_on_sigterm_with_code_0(tmp_path):
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        proc = subprocess.Popen(hostless_core_argv(sys.executable), cwd=tmp_path,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=_env(AWG_CORE_STATE=str(tmp_path / "st"), AWG_CORE_SOCK=path,
                                         AWG_CORE_SCRIPTS=str(tmp_path) + "/",
                                         AWG_CORE_AGENT_UID=str(os.getuid())))
        try:
            end = time.monotonic() + 30
            while not os.path.exists(path) and proc.poll() is None and time.monotonic() < end:
                time.sleep(0.02)
            assert os.path.exists(path), f"сокет не появился: код {proc.poll()}"
            proc.send_signal(signal.SIGTERM)
            _, err = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=10)
        assert proc.returncode == 0, f"код {proc.returncode}\n{err[-2000:]}"
        assert "Traceback" not in err, err[-2000:]
        assert not os.path.exists(path), "файл сокета остался после SIGTERM"


# ── остановка: что модули сохраняют напоследок ───────────────────────────────
def _with_stop(monkeypatch, stop_fn):
    """Сборка core, у которой остановка — `stop_fn`; остальное как есть."""
    built = core_main.server.build

    def build(host, desired, **kw):
        core = built(host, desired, **kw)
        return type(core)(core.dispatcher, core.restore, core.check, stop_fn)

    monkeypatch.setattr(core_main.server, "build", build)


async def _serve_and_stop(tmp_path):
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        await _until(lambda: os.path.exists(path) or task.done())
        assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
        stop.set()
        await asyncio.wait_for(task, 10)
        assert not os.path.exists(path), "сокет не снят"


async def test_serve_calls_core_stop_once_on_stop(tmp_path, no_programs, monkeypatch):
    """Снимок наученного транзита делается при остановке — один раз."""
    calls = []
    _with_stop(monkeypatch, lambda: calls.append("stop"))
    await _serve_and_stop(tmp_path)
    assert calls == ["stop"], calls


async def test_failing_core_stop_does_not_hold_the_stop(tmp_path, no_programs, monkeypatch, caplog):
    def stop():
        raise RuntimeError("снимок не записан")
    _with_stop(monkeypatch, stop)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        await _serve_and_stop(tmp_path)
    failed = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(failed) == 1 and failed[0].exc_info and failed[0].exc_info[0] is RuntimeError, caplog.text
    assert any("core остановлен" in r.getMessage() for r in caplog.records), caplog.text


def test_process_with_failing_stop_still_exits_0_on_sigterm(tmp_path):
    """Сбой сохранения при остановке — строка в журнал, а юнит видит обычную
    остановку (код 0): иначе systemd считал бы каждую остановку аварией."""
    argv = hostless_core_argv(sys.executable)
    argv[-1] = ("import awgbot.core.route.ops as ops\n"
                "def stop(self):\n"
                "    raise RuntimeError('сохранение сорвалось')\n"
                "ops.Route.stop = stop\n") + argv[-1]
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        proc = subprocess.Popen(argv, cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=_env(AWG_CORE_STATE=str(tmp_path / "st"), AWG_CORE_SOCK=path,
                                         AWG_CORE_SCRIPTS=str(tmp_path) + "/",
                                         AWG_CORE_AGENT_UID=str(os.getuid())))
        try:
            end = time.monotonic() + 30
            while not os.path.exists(path) and proc.poll() is None and time.monotonic() < end:
                time.sleep(0.02)
            assert os.path.exists(path), f"сокет не появился: код {proc.poll()}"
            proc.send_signal(signal.SIGTERM)
            _, err = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=10)
        assert proc.returncode == 0, f"код {proc.returncode}\n{err[-2000:]}"
        assert "сохранение сорвалось" in err and "core остановлен" in err, err[-2000:]
        assert not os.path.exists(path)


# ── каталог скриптов: от окружения до модуля перехвата DNS ───────────────────
async def test_serve_hands_the_scripts_folder_to_the_build(tmp_path, no_programs, monkeypatch):
    """Каталог скриптов из настроек процесса доходит до сборки: без него
    модуль перехвата DNS отказывал бы `unavailable`, и таблица не вставала бы
    ни по команде бота, ни после перезагрузки."""
    seen = []
    built = core_main.server.build

    def build(host, desired, **kw):
        seen.append(kw.get("scripts"))
        return built(host, desired, **kw)
    monkeypatch.setattr(core_main.server, "build", build)
    await _serve_and_stop(tmp_path)
    assert seen == [str(tmp_path) + "/"], seen


@pytest.mark.parametrize("deployed", [True, False], ids=["unit", "no-unit"])
async def test_serve_puts_the_dns_table_back_only_where_the_routing_unit_is(tmp_path, monkeypatch, deployed):
    """Старт процесса над хостом без таблицы перехвата (перезагрузка, живой
    хост после обновления): лежит файл юнита обвязки маршрутизации — генератор
    из каталога скриптов юнита запускается с `--dns-table`; файла нет — не
    запускается вовсе. Хост настоящий (`LinuxHost`, файл проверяется на
    диске); путь юнита уведён во временный каталог, чтобы не писать в
    системный, а `nft` — подставной с кодом 1 («таблицы нет»)."""
    from awgbot.core.dns import ops as dns_ops
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "nft").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")       # таблицы нет
    (bin_dir / "nft").chmod(0o755)
    monkeypatch.setattr(host_mod, "PATH_ENV", f"{bin_dir}:/usr/bin:/bin")
    unit = tmp_path / "systemd" / "awg-bot-routing.service"
    unit.parent.mkdir()
    if deployed:
        unit.write_text("[Unit]\n", encoding="utf-8")
    monkeypatch.setattr(dns_ops, "UNIT", str(unit))
    scripts = tmp_path / "install"
    scripts.mkdir()
    seen = tmp_path / "ran"
    gen = scripts / "routing-host-setup.sh"
    gen.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{seen}"\n', encoding="utf-8")
    gen.chmod(0o755)
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(scripts) + "/",
                                  awg_dir=str(tmp_path / "awg"), agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        await _until(lambda: os.path.exists(path) or task.done())
        assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
        stop.set()
        await asyncio.wait_for(task, 10)
    if deployed:
        assert seen.exists() and seen.read_text(encoding="utf-8").splitlines()[0] == "--dns-table", \
            "старт не вернул таблицу перехвата генератором из каталога скриптов"
    else:
        assert not seen.exists(), "старт поставил перехват на хосте без закреплённой обвязки"
