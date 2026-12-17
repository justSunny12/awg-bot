"""`update.apply` — приём архива и подписи, проверка ключами поставки, отказ понижению,
установщик временным юнитом; `update.state` — занятость установки.

Подписи — тестовыми семенами (`_make.SEEDS`), ключи «поставки» — их открытые части в каталоге
под корнем; настоящий ключ выпусков тестам недоступен.

Цена ошибки: архив без подписи ключом поставки (или подписанный, но другой) ушёл установщику —
на хост от root встал чужой код; выпуск старше установленного принят — старая уязвимая версия
ставится «обновлением» мимо `awg-bot rollback` и его снимка данных; отказ оставил архив или
подпись на диске — десятки мегабайт на каждую попытку и чужой файл рядом с принятым; две
установки разом — два установщика над одним каталогом кода; «занято» не видно — подключение
шлюза или смена ключей линка начинаются посреди установки.
"""
from __future__ import annotations

import errno
import logging
import os
import tempfile
import threading

import pytest

from awgbot.core.os import fileops
from awgbot.core.update.model import ARCHIVE_MAX, Accepted
from awgbot.core.update.spawn import SPAWN_S

from tests5.core.update import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.system import alive

HOLD = "a1b2c3d4"


@pytest.fixture()
def host(core_system, core_env):
    """Хост с установщиком, `systemd-run` и тестовыми ключами поставки обеих ролей."""
    mk.installer(core_system)
    mk.delivery(core_system, core_env)
    return core_system


def _fd(data: bytes) -> int:
    f = tempfile.TemporaryFile()
    f.write(data)
    f.flush()
    fd = os.dup(f.fileno())
    f.close()
    os.lseek(fd, 0, os.SEEK_SET)
    return fd


def _apply(caller, data: bytes, sig: str, *, hold: str = "", sha256: str | None = None, refused: bool = False):
    fd = _fd(data)
    try:
        kw = dict(archive=fd, sig=sig, hold=hold, sha256=sha256 if sha256 is not None else mk.sha(data))
        got = caller.refused("update.apply", **kw) if refused else caller.call("update.apply", **kw)
        os.fstat(fd)                                   # экземпляр вызывающего не закрыт исполнителем
        return got
    finally:
        os.close(fd)


def _nothing_left(system, data: bytes, sig: str) -> None:
    assert mk.spawns(system) == [], "отвергнутый архив ушёл установщику"
    blobs = [data] + ([sig.encode()] if sig else [])
    assert mk.files_holding(system, *blobs) == [], "после отказа остались архив или подпись"


def _accepted_pair(system, data: bytes, sig: str) -> str:
    """Один временный юнит `__update <архив>`; архив — копией в файле службы хоста, подпись —
    рядом (`<архив>.sig`)."""
    [unit] = mk.spawns(system)
    words = mk.command(system, unit)
    assert words[:1] == ("__update",), words
    paths = [system.logical(a) for a in words[1:] if system.logical(a).startswith("/")]
    [path] = [p for p in paths if system.exists(p) and system.read(p) == data]
    if sig:
        assert system.read(path + ".sig") == sig.encode(), \
            "принятая подпись не легла рядом с архивом — набор шлюза повезёт архив без неё"
    assert system.calls("awg-bot") == [], "служба хоста ждёт установщика вместо временного юнита"
    return path


# ── подписанный архив ────────────────────────────────────────────────────────
@pytest.mark.parametrize("role", ["main", "spare"])
def test_an_archive_signed_by_a_key_of_the_delivery_goes_to_the_installer(host, core_as, role):
    data = mk.archive()
    sig = mk.sign(data, mk.SEEDS[role])
    got = _apply(core_as("agent"), data, sig, hold=HOLD)
    assert got == Accepted(mk.newer(), mk.sha(data), True), got
    _accepted_pair(host, data, sig)
    [unit] = mk.spawns(host)
    assert any(HOLD in a for a in unit.args), "шаг набора не дошёл до установщика — прежнее не удержится"


def test_a_signature_that_does_not_land_beside_the_archive_does_not_stop_the_install(host, core_as, monkeypatch,
                                                                                     caplog):
    """Запись `<архив>.sig` отказала: установка всё равно идёт (пара для набора шлюза — без подписи), а
    отказ виден строкой журнала службы хоста с версией — молча набор повёз бы архив без подписи."""
    real = fileops.place

    def place(folder, name, source, **kw):
        if name.endswith(".sig"):
            raise OSError(errno.EIO, "DUMMY")
        return real(folder, name, source, **kw)

    monkeypatch.setattr(fileops, "place", place)
    data = mk.archive()
    with caplog.at_level(logging.WARNING):
        got = _apply(core_as("agent"), data, mk.sign(data), hold=HOLD)
    assert got == Accepted(mk.newer(), mk.sha(data), True), got
    path = _accepted_pair(host, data, "")
    assert not host.exists(path + ".sig")
    told = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name.startswith("awgbot.core")]
    assert [m for m in told if "подпись" in m and mk.newer() in m], caplog.text


def test_a_signature_made_by_the_release_tool_is_accepted(host, core_as, tmp_path):
    data = mk.archive()
    sig = mk.tool_sign(data, str(host.path(mk.KEYS_DIR)), "main", tmp_path)
    assert _apply(core_as("agent"), data, sig).signed is True


def test_the_sha_named_by_the_agent_does_not_overrule_a_valid_signature(host, core_as):
    """Подпись верна, а агент назвал другой sha256: решает подпись, в ответе — посчитанный."""
    data = mk.archive()
    got = _apply(core_as("agent"), data, mk.sign(data), sha256="0" * 64)
    assert got.signed and got.sha256 == mk.sha(data), got


def test_each_install_gets_its_own_archive_file(host, core_as):
    data = mk.archive()
    for _ in range(2):
        _apply(core_as("agent"), data, mk.sign(data))
        mk.finished(host)
    units = mk.spawns(host)
    assert len(units) == 2 and mk.command(host, units[0]) != mk.command(host, units[1]), \
        "второй приём лёг поверх архива первого"


def _forged(data):
    import json
    doc = json.loads(mk.sign(data))
    doc["sig"] = __import__("base64").b64encode(bytes(64)).decode()
    return json.dumps(doc)


def _rewritten(data):
    """Подписан другой sha256, а поле переписано на настоящий."""
    return mk.sign(data, sha256="0" * 64).replace("0" * 64, mk.sha(data))


CASES = {
    "unknown_key": lambda d: (d, mk.sign(d, mk.STRANGER_SEED)),
    "bad_signature": lambda d: (d, _forged(d)),
    "rewritten_sha": lambda d: (d, _rewritten(d)),
    "sha_mismatch": lambda d: (mk.archive(extra=b"evil"), mk.sign(d)),
    "version_mismatch": lambda d: (d, mk.sign(d, version=mk.newer(mk.newer()))),
    "no_version": lambda d: (mk.archive(version_file=False), mk.sign(mk.archive(version_file=False),
                                                                   version=mk.newer())),
    "archive": lambda d: (b"not a tarball", mk.sign(b"not a tarball", version=mk.newer())),
    "sig_shape_empty_doc": lambda d: (d, "{}"),
    "sig_shape_not_ascii": lambda d: (d, mk.sign(d).strip() + "é"),
    "sig_shape_garbage": lambda d: (d, "?"),
    "no_sig": lambda d: (d, ""),
}
WHY = {"rewritten_sha": "bad_signature", "sig_shape_empty_doc": "sig_shape", "sig_shape_not_ascii": "sig_shape",
       "sig_shape_garbage": "sig_shape"}


@pytest.mark.parametrize("case", sorted(CASES))
def test_every_refusal_of_the_check_is_denied_with_its_code_and_leaves_nothing(host, core_as, case):
    data, sig = CASES[case](mk.archive())
    err = _apply(core_as("agent"), data, sig, refused=True)
    outcome.assert_refusal(err, "denied", WHY.get(case, case))
    _nothing_left(host, data, sig)


def test_a_damaged_key_of_the_delivery_denies_everything(core_system, core_env, core_as):
    """Файл ключа поставки испорчен — это не «ключей нет»: приёма по sha256 не будет."""
    mk.installer(core_system)
    mk.delivery(core_system, core_env, broken="spare")
    data = mk.archive()
    sig = mk.sign(data)
    outcome.assert_refusal(_apply(core_as("agent"), data, sig, refused=True), "denied", "keys")
    _nothing_left(core_system, data, sig)


# ── понижения нет ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("version", [mk.older(), mk.older() + ".9"], ids=["x.y.z", "x.y.z.p"])
def test_a_signed_release_older_than_the_installed_one_is_denied_naming_both(host, core_as, version):
    """Подпись верна, выпуск старше установленного: назад — только `awg-bot rollback` по снимку."""
    data = mk.archive(version)
    sig = mk.sign(data)
    err = _apply(core_as("agent"), data, sig, refused=True)
    outcome.assert_refusal(err, "denied", "older", installed=mk.INSTALLED, version=version)
    _nothing_left(host, data, sig)


@pytest.mark.parametrize("version", [mk.INSTALLED, mk.hotfix(), mk.newer()], ids=["same", "hotfix", "newer"])
def test_the_same_or_a_newer_release_by_all_digits_is_not_a_downgrade(host, core_as, version):
    data = mk.archive(version)
    got = _apply(core_as("agent"), data, mk.sign(data))
    assert got == Accepted(version, mk.sha(data), True), got


def test_without_keys_an_older_release_is_denied_too(core_system, core_env, core_as):
    """Сборка без ключей принимает по sha256, но вниз не идёт и так."""
    mk.installer(core_system)
    mk.delivery(core_system, core_env, roles=())
    data = mk.archive(mk.older())
    err = _apply(core_as("agent"), data, "", refused=True)
    outcome.assert_refusal(err, "denied", "older", installed=mk.INSTALLED, version=mk.older())
    _nothing_left(core_system, data, "")


# ── сборка без ключей ────────────────────────────────────────────────────────
@pytest.mark.parametrize("sig", ["", "{}", "DUMMY: подпись есть, а проверить нечем"])
def test_without_keys_an_archive_is_taken_by_the_sha_the_agent_checked(core_system, core_env, core_as, sig):
    mk.installer(core_system)
    mk.delivery(core_system, core_env, roles=())
    data = mk.archive()
    got = _apply(core_as("agent"), data, sig)
    assert got == Accepted(mk.newer(), mk.sha(data), False), got
    _accepted_pair(core_system, data, "")


def test_without_keys_another_sha_is_denied_as_unsigned(core_system, core_env, core_as):
    mk.installer(core_system)
    mk.delivery(core_system, core_env, roles=())
    data = mk.archive()
    err = _apply(core_as("agent"), data, "", sha256="0" * 64, refused=True)
    outcome.assert_refusal(err, "denied", "sha_mismatch", signed=False)
    _nothing_left(core_system, data, "")


@pytest.mark.parametrize("data, why", [(b"not a tarball", "archive"), (None, "no_version")])
def test_without_keys_an_archive_without_a_version_is_denied(core_system, core_env, core_as, data, why):
    mk.installer(core_system)
    mk.delivery(core_system, core_env, roles=())
    data = mk.archive(version_file=False) if data is None else data
    outcome.assert_refusal(_apply(core_as("agent"), data, "", refused=True), "denied", why)
    _nothing_left(core_system, data, "")


# ── вход ─────────────────────────────────────────────────────────────────────
def test_an_archive_over_the_limit_is_limit_file_and_nothing_is_copied(host, core_as):
    f = tempfile.TemporaryFile()
    os.ftruncate(f.fileno(), ARCHIVE_MAX + 1)              # разреженный файл: места не занимает
    fd = os.dup(f.fileno())
    f.close()
    try:
        err = core_as("agent").refused("update.apply", archive=fd, sig="", hold="", sha256="0" * 64)
    finally:
        os.close(fd)
    outcome.assert_refusal(err, "limit", "file", max=ARCHIVE_MAX)
    assert host.calls() == [] and not [p for p, d in host.tree("/").items() if len(d) > ARCHIVE_MAX // 2]


def test_a_pipe_instead_of_a_file_is_invalid_fd_kind(host, core_as):
    r, w = os.pipe()
    try:
        err = core_as("agent").refused("update.apply", archive=r, sig="", hold="", sha256="0" * 64)
    finally:
        os.close(r)
        os.close(w)
    outcome.assert_refusal(err, "invalid", "fd_kind")
    assert host.calls() == []


@pytest.mark.parametrize("hold, sha256", [("a1b2;rm", None), ("a b", None), ("шаг", None), ("", "A" * 64),
                                          ("", "g" * 64)],
                         ids=["hold-semicolon", "hold-space", "hold-cyrillic", "sha-upper", "sha-not-hex"])
def test_arguments_not_by_shape_are_invalid_before_anything_is_done(host, core_as, hold, sha256):
    """Шаг набора и sha256 уходят установщику, который работает от root."""
    data = mk.archive()
    err = _apply(core_as("agent"), data, mk.sign(data), hold=hold, sha256=sha256, refused=True)
    assert err.name == "invalid", err
    outcome.check_refusal(err)
    _nothing_left(host, data, mk.sign(data))


# ── отказ запуска ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("how", ["refused", "absent", "no_installer"])
def test_a_unit_that_did_not_start_is_failed_spawn_and_leaves_nothing(host, core_as, how):
    if how == "refused":
        host.program(mk.SPAWN, err="Failed to start transient service unit: Unit exists\n", code=1)
    elif how == "absent":
        host.uninstall(mk.SPAWN)
    else:
        mk.no_installer(host)
    data = mk.archive()
    sig = mk.sign(data)
    err = _apply(core_as("agent"), data, sig, refused=True)
    outcome.assert_refusal(err, "failed", "spawn")
    blobs = mk.files_holding(host, data, sig.encode())
    assert blobs == [], f"установщик не запущен, а архив или подпись остались: {blobs}"
    if how == "no_installer":
        assert host.calls(mk.SPAWN) == [], "без установщика временный юнит всё равно ставился"


def test_a_spawn_that_hangs_is_killed_and_the_archive_removed(host, core_scaled, core_as):
    core_scaled(SPAWN_S)
    host.program(mk.SPAWN, hang=True)
    data = mk.archive()
    sig = mk.sign(data)
    err = _apply(core_as("agent"), data, sig, refused=True)
    assert err.name == "failed", err
    outcome.check_refusal(err)
    [call] = host.calls(mk.SPAWN)
    assert not alive(call.pid), "зависший systemd-run не добит"
    assert mk.files_holding(host, data, sig.encode()) == []


# ── занятость ────────────────────────────────────────────────────────────────
def _state(core_as, cls="agent"):
    return core_as(cls).call("update.state").busy


def test_nothing_running_is_not_busy(host, core_as):
    assert _state(core_as) is False and _state(core_as, "cli") is False


def test_a_second_install_while_the_first_is_handed_over_is_busy_and_the_state_says_so(host, core_as):
    """Первая установка ещё отдаёт архив юниту — вторая `busy{update}`, занятость видна обоим
    классам; первая доходит до конца, затем замок свободен. Ждём факта запуска, не времени."""
    mk.gated(host, "spawn")
    data = mk.archive()
    sig = mk.sign(data)
    first: list = []
    t = threading.Thread(target=lambda: first.append(_apply(core_as("agent"), data, sig)), daemon=True)
    t.start()
    try:
        host.wait_started(mk.SPAWN)
        err = _apply(core_as("agent"), data, sig, refused=True)
        outcome.assert_refusal(err, "busy", "update")
        assert _state(core_as) is True and _state(core_as, "cli") is True
    finally:
        host.open_gate("spawn")
        t.join(30)
    assert first and first[0].signed, first
    assert len(mk.spawns(host)) == 1, "вторая установка ушла установщику"
    assert _state(core_as) is True, "установщик держит замок — «свободно» раньше его конца"
    mk.finished(host)
    assert _state(core_as) is False
    _apply(core_as("agent"), data, sig)
    assert len(mk.spawns(host)) == 2, "после первой установки замок не отпущен"


def test_a_live_installer_holding_the_lock_makes_it_busy(host, core_as):
    mk.live_installer(host)
    assert _state(core_as) is True and _state(core_as, "cli") is True
    data = mk.archive()
    outcome.assert_refusal(_apply(core_as("agent"), data, mk.sign(data), refused=True), "busy", "update")
    _nothing_left(host, data, mk.sign(data))


def test_a_mark_left_by_a_dead_installer_does_not_hold_anything(host, core_as):
    host.file(mk.MARK, f"{mk.dead_pid()}\n")
    assert _state(core_as) is False
    data = mk.archive()
    assert _apply(core_as("agent"), data, mk.sign(data)).signed


def test_a_lock_mark_that_cannot_be_read_is_a_refusal_not_free(host, core_as):
    """«Не узнать» — не «свободно»: по `busy` отказывают ход набора и подключение шлюза."""
    host.unreadable(mk.MARK)
    err = core_as("agent").refused("update.state")
    outcome.assert_refusal(err, "failed")


@pytest.mark.parametrize("kind", ["fifo", "link", "link_to_device", "directory"])
def test_a_mark_that_is_not_a_regular_file_is_failed_read_without_hanging(host, core_as, tmp_path, kind):
    """Каталог данных — агента: канал на месте отметки не держит поток службы хоста (а с ним —
    занятость обновлений и аварийный путь терминала), ссылка не ведёт root к чужому файлу."""
    host.dir(os.path.dirname(mk.MARK))
    if kind == "fifo":
        os.mkfifo(host.path(mk.MARK))
    elif kind == "link":
        target = tmp_path / "pid"
        target.write_text(f"{os.getpid()}\n")
        host.link(mk.MARK, str(target))
    elif kind == "link_to_device":
        host.link(mk.MARK, "/dev/null")
    else:
        host.dir(mk.MARK)
    got: list[object] = []
    t = threading.Thread(target=lambda: got.append(core_as("cli").refused("update.state")), daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive(), "чтение отметки повисло на том, что лежит на её месте"
    outcome.assert_refusal(got[0], "failed", "read")


def _archive_path(host) -> str:
    [unit] = mk.spawns(host)
    words = mk.command(host, unit)
    return next(host.logical(w) for w in words[1:] if host.logical(w).startswith("/"))


def test_the_archive_and_its_signature_lie_in_a_private_directory_of_their_own(host, core_as):
    """Имена прямо в `/tmp` видны любому, а ждут их предсказуемо: занятое заранее имя подписи
    молча оставляло набор шлюза без подписи. Свой каталог `0700` со случайным именем — только
    архив и подпись, и установщику названо, что убрать."""
    data = mk.archive()
    sig = mk.sign(data)
    _apply(core_as("agent"), data, sig)
    path = _archive_path(host)
    folder = os.path.dirname(path)
    assert folder != "/tmp" and os.path.dirname(folder) == "/tmp", path
    assert host.mode(folder) == 0o700 and host.mode(path) == 0o600 and host.mode(path + ".sig") == 0o600
    assert sorted(os.listdir(host.path(folder))) == sorted([os.path.basename(path), os.path.basename(path) + ".sig"])
    [unit] = mk.spawns(host)
    assert any("CLEANUP" in a and host.logical(a.split("=", 2)[-1]) == path for a in unit.args), unit.args


def _tmp_dirs(host):
    return sorted(p.name for p in host.path("/tmp").iterdir() if p.is_dir())


@pytest.mark.parametrize("how", ["denied", "spawn"])
def test_a_refused_install_leaves_no_directory_of_its_own(host, core_as, how):
    before = _tmp_dirs(host)
    data = mk.archive()
    if how == "spawn":
        host.program(mk.SPAWN, err="Failed to start transient service unit\n", code=1)
        sig = mk.sign(data)
    else:
        sig = mk.sign(data, mk.STRANGER_SEED)
    _apply(core_as("agent"), data, sig, refused=True)
    assert _tmp_dirs(host) == before, "после отказа остался каталог архива"
