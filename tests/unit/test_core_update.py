"""core: группа `update` (`core/update/`) — установка выпуска и её служебные
команды: архив агента дескриптором, проверка подписи ключами установленной
поставки, установщик временным юнитом; провод.

Хост — подставной (`FakeHost`): файл архива ложится в его память, `systemd-run`
и установщик — его ответы; дескриптор читается настоящий. Ключи подписи — на
лету, в каталоге теста.

Цена ошибки:
- архив, не подписанный ключом поставки (или подписанный, но другой), ушёл
  установщику — на хост от root встал чужой код;
- без ключей в поставке принят архив не с тем sha256, что агент сверил с
  выпуском, — то же;
- отказ оставил архив в `/tmp` — десятки мегабайт на каждую попытку;
- в окружение временного юнита попало значение не по форме — оно читается
  установщиком от root;
- «не узнать, есть ли на что откатиться» принято за «да» — откат на месте
  остановил сервис и не нашёл прежней версии;
- гостевой экземпляр или процесс открытия резерва дошёл до установки.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
from pathlib import Path

import pytest
from nacl.signing import SigningKey

from awgbot.common import timeouts
from awgbot.core import verify
from awgbot.core.os.host import Done
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.update import api as update_api
from awgbot.core.update import model as M
from awgbot.core.update import ops as U
from awgbot.core.update.ops import Update
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, File, core_over, installer_runs, installer_units, release_tgz

pytestmark = pytest.mark.unit

CHECK = (AWG_BOT, "__update_revert", "--check")
HOST_TIMEOUT = ApiError("failed", {"cmd": "awg-bot", "why": "timeout", "tail": ""})   # как у LinuxHost


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Keys:
    """Ключи подписи поставки в каталоге теста и подпись ими."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir()
        self.main, self.spare = SigningKey.generate(), SigningKey.generate()
        for role, key in (("main", self.main), ("spare", self.spare)):
            (folder / f"{role}.pub").write_text(base64.b64encode(bytes(key.verify_key)).decode() + "\n")

    def sig(self, data: bytes, *, key: SigningKey | None = None, version: str = "5.0.1", sha: str | None = None,
            **over) -> str:
        key = key or self.main
        sha = sha or _sha(data)
        doc = {"v": 1, "key": verify.key_id(bytes(key.verify_key)), "version": version, "sha256": sha,
               "sig": base64.b64encode(key.sign(verify.message(version, sha)).signature).decode()}
        doc.update(over)
        return json.dumps(doc)


@pytest.fixture
def keys(tmp_path) -> _Keys:
    return _Keys(tmp_path / "keys")


def _box(tmp_path, keys_dir: Path | None = None, *, installer: bool = True):
    host = FakeHost(helpers=(AWG_BOT,))
    if installer:
        host.files[AWG_BOT] = File(b"", 0o755)
    return host, Update(host, keys_dir=keys_dir if keys_dir is not None else tmp_path / "no-keys")


def _fd(tmp_path, data: bytes) -> int:
    path = tmp_path / f"blob-{os.urandom(4).hex()}"
    path.write_bytes(data)
    return os.open(path, os.O_RDONLY)


def _closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return True
    return False


def _archives(host) -> list[str]:
    return [p for p in host.files if p.startswith("/tmp/")]


def _refused(up, tmp_path, data: bytes, sig: str, *, hold: str = "", sha: str | None = None) -> ApiError:
    fd = _fd(tmp_path, data)
    with pytest.raises(ApiError) as ei:
        up.apply(fd, sig, hold, sha if sha is not None else _sha(data))
    assert _closed(fd), "дескриптор агента не закрыт после отказа"
    return ei.value


# ── договор ──────────────────────────────────────────────────────────────────

def test_operation_kinds_and_time_classes():
    """Чтение одно — «есть ли на что откатиться» (установщик отвечает до 30 с:
    класс «применение»); остальное — действия того же класса: запуск юнита и
    проверка архива в него укладываются, работы установщика никто не ждёт;
    уборка снимка данных по сроку ждёт итога установщика (до 30 с)."""
    ops = ops_of(update_api.Api, "update")
    assert {n: kind_of(f) for n, f in ops.items()} == {"apply": "act", "alive": "act", "commit": "act",
                                                        "revert": "act", "revert_ready": "read",
                                                        "prev_sweep": "act", "restore": "act"}
    assert {time_ms(f) for f in ops.values()} == {timeouts.CLASS_MS["apply"]}
    assert U.CHECK_S * 1000 < timeouts.CLASS_MS["apply"] and U.SPAWN_S * 1000 < timeouts.CLASS_MS["apply"]
    assert M.ARCHIVE_MAX == 256 << 20 and M.SIG_MAX == verify.SIG_MAX


def test_the_words_of_every_refusal_reason_come_from_the_contract():
    """Слова причин — в договоре: проверки подписи (как у терминального
    обновления) и свои; у агента их не дублируют."""
    assert set(verify.WORDS) < set(M.WORDS) and M.WORDS[M.NO_SIG]
    for why, words in verify.WORDS.items():
        assert M.denial({"why": why}) == words
    assert M.denial({"why": "sha_mismatch", "signed": False}) == M.UNSIGNED_SHA != verify.WORDS["sha_mismatch"]
    assert M.denial({"why": "нечто"}) == "нечто" and M.denial({}) == ""
    assert all("core" not in w.lower() for w in (*M.WORDS.values(), M.UNSIGNED_SHA))


# ── apply: подписанный архив ─────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["main", "spare"])
def test_an_archive_signed_by_a_key_of_the_delivery_goes_to_the_installer(tmp_path, keys, role):
    host, up = _box(tmp_path, keys.folder)
    data = release_tgz("5.0.1")
    fd = _fd(tmp_path, data)
    sig = keys.sig(data, key=getattr(keys, role))
    got = up.apply(fd, sig, "a1b2c3d4", _sha(data))
    assert got == M.Accepted("5.0.1", _sha(data), True)
    assert _closed(fd), "дескриптор агента не закрыт"
    (unit,) = installer_units(host)
    path, sig_path = sorted(_archives(host))
    assert unit.args == ("update", path) and host.files[path] == File(data, 0o600)
    assert sig_path == path + ".sig" and host.files[sig_path] == File(sig.encode(), 0o600), \
        "принятая подпись не легла рядом с архивом — набор шлюза повезёт архив без неё"
    assert path.startswith("/tmp/awg-bot-update-") and path.endswith(".tgz")
    assert unit.unit.startswith("awg-bot-selfupdate-") and unit.timeout == U.SPAWN_S
    assert unit.env == {"AWG_UPDATE_CLEANUP": path, "AWG_UPDATE_HOLD": "a1b2c3d4",
                        "AWG_BOT_VERIFIED_SHA256": _sha(data), "AWG_BOT_SIGNED": role}
    (run,) = [e for e in host.events if e.kind == "run"]
    assert run.argv[:3] == ("systemd-run", "--collect", "--quiet") and run.env == {}, \
        "окружение установщика — только строками --setenv временного юнита"
    assert run.stdin is None


def test_each_installer_unit_and_archive_gets_its_own_name(tmp_path, keys):
    host, up = _box(tmp_path, keys.folder)
    data = release_tgz()
    for _ in range(3):
        up.apply(_fd(tmp_path, data), keys.sig(data), "", _sha(data))
    units = installer_units(host)
    assert len({u.unit for u in units}) == 3 and len({u.args[1] for u in units}) == 3
    assert all("AWG_UPDATE_HOLD" not in u.env for u in units), "не шаг набора — удержания нет"


def test_the_sha_named_by_the_agent_does_not_overrule_the_signature(tmp_path, keys):
    """Подпись верна, а агент назвал другой sha256: архив принят (решает
    подпись), но установщику не говорится, что он сверен с выпуском."""
    host, up = _box(tmp_path, keys.folder)
    data = release_tgz()
    got = up.apply(_fd(tmp_path, data), keys.sig(data), "", "0" * 64)
    assert got.signed and got.sha256 == _sha(data)
    (unit,) = installer_units(host)
    assert "AWG_BOT_VERIFIED_SHA256" not in unit.env and unit.env["AWG_BOT_SIGNED"] == "main"


def _other_key(keys, data):
    return keys.sig(data, key=SigningKey.generate())


def _forged(keys, data):
    doc = json.loads(keys.sig(data))
    doc["sig"] = base64.b64encode(bytes(64)).decode()
    return json.dumps(doc)


@pytest.mark.parametrize("why, make", [
    ("unknown_key", lambda keys, data: (data, _other_key(keys, data))),
    ("bad_signature", lambda keys, data: (data, _forged(keys, data))),
    ("bad_signature", lambda keys, data: (data, keys.sig(data, sha="0" * 64, key=keys.main).replace("0" * 64, _sha(data)))),
    ("sha_mismatch", lambda keys, data: (release_tgz("5.0.1", extra=b"evil"), keys.sig(data))),
    ("version_mismatch", lambda keys, data: (data, keys.sig(data, version="5.0.2"))),
    ("no_version", lambda keys, data: (_no_version(), keys.sig(_no_version()))),
    ("archive", lambda keys, data: (b"not a tarball", keys.sig(b"not a tarball"))),
    ("sig_shape", lambda keys, data: (data, "{}")),
    ("sig_shape", lambda keys, data: (data, keys.sig(data) + "é")),
    ("sig_shape", lambda keys, data: (data, "?")),
    ("no_sig", lambda keys, data: (data, "")),
], ids=["unknown_key", "bad_signature", "rewritten_sha", "sha_mismatch", "version_mismatch", "no_version", "archive",
        "sig_shape", "sig_not_ascii", "sig_oversize_marker", "no_sig"])
def test_every_refusal_of_the_check_is_denied_with_its_reason_and_leaves_no_file(tmp_path, keys, why, make):
    host, up = _box(tmp_path, keys.folder)
    data, sig = make(keys, release_tgz("5.0.1"))
    e = _refused(up, tmp_path, data, sig)
    assert e.name == "denied" and e.data == {"why": why}, e
    assert M.denial(e.data) not in ("", why), "у причины нет слов для человека"
    assert _archives(host) == [] and installer_runs(host) == [], "отвергнутый архив остался или ушёл установщику"
    if why != "no_sig":
        assert [k.kind for k in host.events] == ["write", "remove"]


def _no_version() -> bytes:
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("./awg-bot.sh")
        info.size = 2
        tar.addfile(info, io.BytesIO(b"#!"))
    return buf.getvalue()


def test_a_damaged_key_of_the_delivery_denies_everything(tmp_path, keys):
    """Файл ключа в поставке повреждён — это не «ключей нет»: переходного
    приёма по sha256 не будет, архив не принят."""
    (keys.folder / "spare.pub").write_text("не ключ\n")
    host, up = _box(tmp_path, keys.folder)
    data = release_tgz()
    e = _refused(up, tmp_path, data, keys.sig(data))
    assert e.name == "denied" and e.data == {"why": "keys"}
    assert _archives(host) == [] and installer_runs(host) == []


# ── apply: переходное состояние без ключей ───────────────────────────────────

@pytest.mark.parametrize("sig", ["", "{}", "подпись есть, а проверить нечем"])
def test_without_keys_an_archive_is_taken_by_the_sha_the_agent_checked(tmp_path, caplog, sig):
    """Ключей в поставке ещё нет: архив принят по sha256, который агент сверил
    с выпуском, — с предупреждением в журнал и `signed=False`; подпись, если
    её принесли, проверить нечем — она не читается."""
    host, up = _box(tmp_path)
    data = release_tgz("5.0.1")
    with caplog.at_level("WARNING", logger="awgbot.core"):
        got = up.apply(_fd(tmp_path, data), sig, "", _sha(data))
    assert got == M.Accepted("5.0.1", _sha(data), False)
    assert "нет ключей подписи" in caplog.text and "принят без подписи" in caplog.text
    (unit,) = installer_units(host)
    assert unit.env == {"AWG_UPDATE_CLEANUP": unit.args[1], "AWG_BOT_VERIFIED_SHA256": _sha(data)}, \
        "без подписи роль ключа установщику не называется"


def test_without_keys_another_sha_is_denied(tmp_path):
    host, up = _box(tmp_path)
    data = release_tgz()
    e = _refused(up, tmp_path, data, "", sha="0" * 64)
    assert e.name == "denied" and e.data == {"why": "sha_mismatch", "signed": False}
    assert _archives(host) == [] and installer_runs(host) == []


@pytest.mark.parametrize("data, why", [(b"not a tarball", "archive"), (None, "no_version")])
def test_without_keys_an_archive_without_a_version_is_denied(tmp_path, data, why):
    host, up = _box(tmp_path)
    data = _no_version() if data is None else data
    e = _refused(up, tmp_path, data, "")
    assert e.name == "denied" and e.data == {"why": why}
    assert _archives(host) == [] and installer_runs(host) == []


# ── apply: пределы, аргументы, отказ запуска ─────────────────────────────────

def test_an_archive_over_the_limit_is_refused_before_it_is_copied(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "ARCHIVE_MAX", 64)
    host, up = _box(tmp_path)
    e = _refused(up, tmp_path, b"x" * 65, "")
    assert e.name == "limit" and e.data == {"why": "file", "max": 64}
    assert host.events == [] and _archives(host) == []


def test_a_pipe_instead_of_a_file_is_refused(tmp_path):
    host, up = _box(tmp_path)
    r, w = os.pipe()
    try:
        with pytest.raises(ApiError) as ei:
            up.apply(r, "", "", "0" * 64)
        assert ei.value.name == "invalid" and ei.value.data["why"] == "fd_kind"
        assert _closed(r) and host.events == []
    finally:
        os.close(w)


@pytest.mark.parametrize("hold, sha, path", [
    ("a1b2;rm", None, "hold"), ("шаг", None, "hold"), ("a" * 17, None, "hold"), ("a b", None, "hold"),
    ("", "A" * 64, "sha256"), ("", "0" * 63, "sha256"), ("", "", "sha256"), ("", "g" * 64, "sha256"),
])
def test_arguments_not_by_shape_are_refused_before_anything_is_done(tmp_path, hold, sha, path):
    """Шаг набора и sha256 уходят в окружение установщика, который работает от
    root: не по форме — отказ до копирования архива."""
    host, up = _box(tmp_path)
    data = release_tgz()
    e = _refused(up, tmp_path, data, "", hold=hold, sha=sha)
    assert e.name == "invalid" and e.data["path"] == path
    assert host.events == []


@pytest.mark.parametrize("answer, data", [
    (Done(1, "", "Failed to start transient service unit: Unit exists\n"), {"cmd": "systemd-run", "code": 1}),
    (ApiError("unavailable", {"cmd": "systemd-run"}), {"cmd": "systemd-run", "why": "absent"}),
    (ApiError("failed", {"cmd": "systemd-run", "why": "timeout", "tail": ""}), {"cmd": "systemd-run", "why": "timeout"}),
], ids=["refused", "absent", "timeout"])
def test_a_unit_that_did_not_start_is_failed_and_the_archive_is_removed(tmp_path, keys, answer, data):
    host, up = _box(tmp_path, keys.folder)
    host.on(("systemd-run",), answer)
    blob = release_tgz()
    e = _refused(up, tmp_path, blob, keys.sig(blob))
    assert e.name == "failed" and data.items() <= e.data.items(), e
    assert _archives(host) == [], "установщик не запущен, а архив или подпись остались"
    assert host.kinds() == ["write", "write", "run", "remove", "remove"]


def test_without_the_installer_nothing_is_taken_or_started(tmp_path):
    host, up = _box(tmp_path, installer=False)
    data = release_tgz()
    e = _refused(up, tmp_path, data, "")
    assert e.name == "failed" and e.data == {"cmd": "awg-bot", "why": "absent"}
    assert host.events == []
    for call in (up.alive, up.commit, up.revert, up.revert_ready):
        with pytest.raises(ApiError) as ei:
            call()
        assert ei.value.name == "failed" and ei.value.data["why"] == "absent"
    assert host.events == []


def test_a_second_install_while_one_is_being_checked_is_busy(tmp_path):
    """Вторая установка, пока первая проверяет архив и запускает юнит, —
    «занято»: двух установщиков разом не будет. Ждём события, не времени."""
    host, up = _box(tmp_path)
    data = release_tgz()
    inside, go = threading.Event(), threading.Event()

    def slow(argv, stdin):
        inside.set()
        assert go.wait(30)
        return Done(0, "", "")
    host.on(("systemd-run",), slow)
    first: list = []
    t = threading.Thread(target=lambda: first.append(up.apply(_fd(tmp_path, data), "", "", _sha(data))))
    t.start()
    try:
        assert inside.wait(30)
        e = _refused(up, tmp_path, data, "")
        assert e.name == "busy" and e.data == {"why": "update"}
    finally:
        go.set()
        t.join(30)
    assert first and first[0].version == "5.0.1"
    assert len(installer_units(host)) == 1
    up.apply(_fd(tmp_path, data), "", "", _sha(data))            # замок отпущен
    assert len(installer_units(host)) == 2


# ── служебные команды установщика ────────────────────────────────────────────

@pytest.mark.parametrize("op, args, prefix", [
    ("alive", ("__update_guard", "--alive"), "awg-bot-update-commit-"),
    ("commit", ("__update_commit",), "awg-bot-update-commit-"),
    ("revert", ("__update_revert",), "awg-bot-update-revert-"),
])
def test_the_installer_commands_go_as_transient_units_without_waiting(tmp_path, op, args, prefix):
    host, up = _box(tmp_path)
    assert getattr(up, op)() is None
    (unit,) = installer_units(host)
    assert unit.args == args and unit.unit.startswith(prefix) and unit.env == {} and unit.timeout == U.SPAWN_S
    (argv,) = host.commands()
    assert argv[:3] == ("systemd-run", "--collect", "--quiet") and argv[-len(args) - 1] == AWG_BOT
    host.on(("systemd-run",), Done(1, "", "Failed to start transient service unit\n"))
    with pytest.raises(ApiError) as ei:
        getattr(up, op)()
    assert ei.value.name == "failed" and ei.value.data["cmd"] == "systemd-run" and "transient" in ei.value.data["tail"]
    host.on(("systemd-run",), ApiError("unavailable", {"cmd": "systemd-run"}))
    with pytest.raises(ApiError) as ei:
        getattr(up, op)()
    assert ei.value.name == "failed" and ei.value.data == {"cmd": "systemd-run", "why": "absent"}


@pytest.mark.parametrize("code, want", [(0, True), (2, False)])
def test_revert_ready_answers_by_the_code_of_the_installer(tmp_path, code, want):
    """Проверка ничего не останавливает — идёт обычным запуском с ожиданием
    кода, не юнитом: 0 — есть на что откатиться, 2 — нет."""
    host, up = _box(tmp_path)
    host.on(CHECK, Done(code, "", ""))
    assert up.revert_ready() is want
    (run,) = [e for e in host.events if e.kind == "run"]
    assert run.argv == CHECK and run.timeout == U.CHECK_S and run.env == {}


@pytest.mark.parametrize("answer", [Done(1, "", "нужен root"), Done(127, "", ""), HOST_TIMEOUT,
                                    ApiError("unavailable", {"cmd": "awg-bot"})],
                         ids=["code-1", "code-127", "timeout", "absent"])
def test_revert_ready_that_cannot_tell_refuses_instead_of_answering_no(tmp_path, caplog, answer):
    host, up = _box(tmp_path)
    host.on(CHECK, answer)
    with caplog.at_level("WARNING", logger="awgbot.core"):
        with pytest.raises(ApiError) as ei:
            up.revert_ready()
    assert ei.value.name in ("failed", "unavailable")
    assert "проверка отката не ответила" in caplog.text


# ── провод ───────────────────────────────────────────────────────────────────

def _wire(tmp_path, client: str = "agent", keys_dir: Path | None = None):
    host = FakeHost(helpers=(AWG_BOT,))
    host.files[AWG_BOT] = File(b"", 0o755)
    built = core_over(host, tmp_path / "desired", update_keys=keys_dir)
    ip = InProc(built.dispatcher, client=client, part=client if client != "cli" else "agent", via="core")
    ip.hello()
    return host, remote(update_api.Api, "update", ip)


def test_the_archive_goes_over_the_wire_as_a_descriptor_and_stays_with_the_caller(tmp_path, keys):
    """По проводу идёт номер дескриптора, сам он — рядом; core получает свой
    экземпляр и закрывает его, экземпляр агента остаётся открытым — агент
    закрывает его сам. Позиция дескриптора на приём не влияет."""
    host, stub = _wire(tmp_path, keys_dir=keys.folder)
    data = release_tgz("5.0.1")
    fd = _fd(tmp_path, data)
    try:
        os.lseek(fd, 0, os.SEEK_END)
        got = stub.apply(fd, keys.sig(data), "a1b2c3d4", _sha(data))
        assert got == M.Accepted("5.0.1", _sha(data), True)
        assert not _closed(fd), "экземпляр агента закрыт исполнителем"
        (unit,) = installer_units(host)
        assert host.files[unit.args[1]].data == data
        with pytest.raises(RemoteError) as ei:
            stub.apply(fd, "", "", _sha(data))
        assert ei.value.name == "denied" and ei.value.data == {"why": "no_sig"} and ei.value.via == "core"
    finally:
        os.close(fd)
    assert stub.revert_ready() is True
    assert stub.alive() is None and stub.commit() is None and stub.revert() is None
    assert installer_runs(host)[1:] == [["__update_revert", "--check"], ["__update_guard", "--alive"],
                                        ["__update_commit"], ["__update_revert"]]


def test_arguments_over_their_limits_do_not_leave_the_caller(tmp_path):
    """Подпись длиннее предела и шаг набора длиннее шестнадцати знаков —
    ошибка вызывающего кода до соединения: в строку провода они не идут."""
    host, stub = _wire(tmp_path)
    data = release_tgz()
    fd = _fd(tmp_path, data)
    try:
        for sig, hold, sha in (("x" * (verify.SIG_MAX + 1), "", _sha(data)), ("", "a" * 17, _sha(data)),
                               ("", "", "0" * 63)):
            with pytest.raises(ValueError):
                stub.apply(fd, sig, hold, sha)
    finally:
        os.close(fd)
    assert host.events == []


@pytest.mark.parametrize("client", ["guest", "open"])
def test_only_the_agent_of_the_host_may_install(tmp_path, client):
    """Гостевой агент и процесс открытия резерва операций установки не видят:
    для них таких операций нет."""
    host, stub = _wire(tmp_path, client)
    data = release_tgz()
    fd = _fd(tmp_path, data)
    try:
        for call in (lambda: stub.apply(fd, "", "", _sha(data)), stub.alive, stub.commit, stub.revert,
                     stub.revert_ready, stub.prev_sweep):
            with pytest.raises(RemoteError) as ei:
                call()
            assert ei.value.name == "unknown_op", ei.value
    finally:
        os.close(fd)
    assert host.events == []
