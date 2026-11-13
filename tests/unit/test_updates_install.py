"""Агент: установка выпуска и её служебные команды через службу хоста
(`domain/updinstall.py`) и вызывающие — кнопка и шаг набора
(`apply_update`), команды шлюза, набор сервера, отметка жизни, перезапуск бота.

Служба хоста — в том же процессе над подставным хостом (`core_inproc`): что
ушло установщику, видно по его командам; ключи подписи — на лету, в каталоге
теста.

Цена ошибки:
- отказ службы хоста дошёл до человека кодом или словом `core`, а не причиной;
- после отказа остался флаг `update_pending` — следующий перезапуск по любой
  причине приносит ложное «не обновился до X»;
- подпись выпуска не скачана или потеряна по дороге — с ключами в поставке
  не обновится ни один хост;
- «не узнать, есть ли на что откатиться» принято за «да» — откат на месте
  остановил сервис и не нашёл прежней версии;
- гостевой экземпляр дошёл до службы хоста — обновляет и перезапускает хост
  резерва.
"""
from __future__ import annotations

import base64
import hashlib
import json

import pytest
from nacl.signing import SigningKey

from awgbot.common import config
from awgbot.core import verify
from awgbot.core.os.host import Done
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.update import model as M
from awgbot.core.update import ops as U
from awgbot.domain.selfupdate import marks
from awgbot.domain.services import ServiceError
from awgbot.agent.updates.github import release as ghrel
from awgbot.domain import updinstall
from awgbot.domain.releases import github as ghub
from awgbot.agent.updates.github import fetch as ghfetch
from awgbot.common.netbytes import Asset
from awgbot.proto.errors import ApiError
from tests.corekit import installer_units, release_tgz
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel

fleet = _fc.fleet
pytestmark = pytest.mark.unit

CHECK = (AWG_BOT, "__update_revert", "--check")
_REAL_CHECK = marks.revert_check


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Keys:
    def __init__(self, folder) -> None:
        self.folder = folder
        folder.mkdir()
        self.main = SigningKey.generate()
        (folder / "main.pub").write_text(base64.b64encode(bytes(self.main.verify_key)).decode() + "\n")

    def sig(self, data: bytes, *, key: SigningKey | None = None, version: str = "5.0.1", **over) -> bytes:
        key = key or self.main
        sha = _sha(data)
        doc = {"v": 1, "key": verify.key_id(bytes(key.verify_key)), "version": version, "sha256": sha,
               "sig": base64.b64encode(key.sign(verify.message(version, sha)).signature).decode()}
        doc.update(over)
        return json.dumps(doc).encode()


@pytest.fixture
def keys(tmp_path, core_inproc) -> _Keys:
    """Ключи подписи в поставке: служба хоста теста собирается уже с ними."""
    made = _Keys(tmp_path / "release-keys")
    core_inproc.update_keys = made.folder
    return made


def _why(call) -> str:
    with pytest.raises(ghrel.UpdateError) as ei:
        call()
    text = str(ei.value)
    assert "core" not in text.lower(), f"слово core дошло до человека: {text}"
    return text


# ── apply: принятое ──────────────────────────────────────────────────────────

def test_a_signed_delivery_goes_to_the_host_service_with_its_signature(core_inproc, keys):
    data = release_tgz("5.0.1")
    assert updinstall.apply(data, hold="a1b2c3d4", sha256=_sha(data), sig=keys.sig(data)) is None
    assert core_inproc.calls == ["update.apply"]
    (unit,) = installer_units(core_inproc.host)
    assert unit.args[0] == "update" and core_inproc.host.files[unit.args[1]].data == data
    assert unit.env == {"AWG_UPDATE_CLEANUP": unit.args[1], "AWG_UPDATE_HOLD": "a1b2c3d4",
                        "AWG_BOT_VERIFIED_SHA256": _sha(data), "AWG_BOT_SIGNED": "main"}


def test_without_keys_the_delivery_is_taken_by_its_sha_and_the_log_says_so(core_inproc, caplog):
    """Переходное состояние: ключей в поставке нет — архив принят по sha256,
    подпись (есть она или нет) не читается; агент пишет об этом в журнал."""
    data = release_tgz("5.0.1")
    with caplog.at_level("WARNING", logger="awgbot.updates"):
        updinstall.apply(data, sha256=_sha(data))
        updinstall.apply(data, sha256=_sha(data), sig=b"x" * 5000)
    assert caplog.text.count("принят службой хоста без подписи") == 2
    units = installer_units(core_inproc.host)
    assert len(units) == 2 and all("AWG_BOT_SIGNED" not in u.env for u in units)


@pytest.mark.parametrize("hold, want", [(True, "1"), (False, None), ("", None), ("c0ffee11", "c0ffee11")])
def test_the_hold_is_the_step_id_or_a_plain_flag(core_inproc, hold, want):
    data = release_tgz()
    updinstall.apply(data, hold=hold, sha256=_sha(data))
    (unit,) = installer_units(core_inproc.host)
    assert unit.env.get("AWG_UPDATE_HOLD") == want


# ── apply: отказ словами ─────────────────────────────────────────────────────

@pytest.mark.parametrize("why, make", [
    ("unknown_key", lambda k, d: (d, k.sig(d, key=SigningKey.generate()))),
    ("bad_signature", lambda k, d: (d, k.sig(d, sig=base64.b64encode(bytes(64)).decode()))),
    ("sha_mismatch", lambda k, d: (release_tgz("5.0.1", extra=b"evil"), k.sig(d))),
    ("version_mismatch", lambda k, d: (d, k.sig(d, version="5.0.2"))),
    ("no_version", lambda k, d: (b"\x1f\x8b" + b"junk", None)),
    ("sig_shape", lambda k, d: (d, b"{}")),
    ("sig_shape", lambda k, d: (d, b"\xff\xfe")),
    ("sig_shape", lambda k, d: (d, k.sig(d) + b" " * verify.SIG_MAX)),
    ("no_sig", lambda k, d: (d, b"")),
    ("no_sig", lambda k, d: (d, None)),
], ids=["unknown_key", "bad_signature", "sha_mismatch", "version_mismatch", "archive", "sig_shape", "sig_not_ascii",
        "sig_oversize", "no_sig", "sig_none"])
def test_a_refused_delivery_is_said_in_the_words_of_the_contract(core_inproc, keys, why, make):
    """Причина отказа — словами из договора службы хоста, одна строка
    «обновление отклонено: …»; установщик не запущен, архива не осталось."""
    data, sig = make(keys, release_tgz("5.0.1"))
    if why == "no_version":                              # не архив вовсе: подпись — над ним же
        sig, why = keys.sig(data), "archive"
    text = _why(lambda: updinstall.apply(data, sha256=_sha(data), sig=sig))
    assert text == f"обновление отклонено: {M.WORDS[why]}", text
    assert installer_units(core_inproc.host) == []
    assert [p for p in core_inproc.host.files if p.startswith("/tmp/")] == []


def test_without_keys_a_delivery_with_another_sha_is_said_in_its_own_words(core_inproc):
    data = release_tgz()
    text = _why(lambda: updinstall.apply(data, sha256="0" * 64))
    assert text == f"обновление отклонено: {M.UNSIGNED_SHA}" and "подпись" not in text
    assert installer_units(core_inproc.host) == []


def test_a_delivery_over_the_limit_is_said_with_the_limit(core_inproc, monkeypatch):
    monkeypatch.setattr(U, "ARCHIVE_MAX", 16)
    text = _why(lambda: updinstall.apply(b"x" * 17, sha256=_sha(b"x" * 17)))
    assert text == "обновление отклонено: архив поставки больше 256 МБ"


@pytest.mark.parametrize("sha", ["", "abc", "A" * 64])
def test_a_delivery_without_a_checked_sha_does_not_reach_the_host_service(core_inproc, sha):
    text = _why(lambda: updinstall.apply(release_tgz(), sha256=sha))
    assert "нет sha256" in text and core_inproc.calls == []


@pytest.mark.parametrize("answer, want", [
    (Done(1, "", "Failed to start transient service unit: Access denied\n"),
     "запуск обновления: служба хоста отказала (failed) — systemd-run: Failed to start transient service unit: "
     "Access denied"),
    (ApiError("unavailable", {"cmd": "systemd-run"}),
     "запуск обновления: служба хоста отказала (failed, absent) — systemd-run"),
    (ApiError("busy", {"why": "update"}), "запуск обновления: служба хоста занята (update)"),
], ids=["refused", "absent", "busy"])
def test_an_installer_that_did_not_start_is_said_with_the_program_and_its_tail(core_inproc, answer, want):
    core_inproc.host.on(("systemd-run",), answer)
    data = release_tgz()
    assert _why(lambda: updinstall.apply(data, sha256=_sha(data))) == want
    assert [p for p in core_inproc.host.files if p.startswith("/tmp/")] == []


def test_an_absent_host_service_is_said_without_its_name(monkeypatch):
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError

    class Gone:
        via = "core"

        def call(self, *a, **k):
            raise RemoteError("unavailable", {"why": "absent"}, via="core")
    coreclient.use(Gone())
    data = release_tgz()
    assert _why(lambda: updinstall.apply(data, sha256=_sha(data))) == \
        "запуск обновления: служба хоста отказала (unavailable, absent)"
    for call, what in ((updinstall.alive, "фиксация обновления"), (updinstall.commit, "фиксация набора"),
                       (updinstall.revert, "откат набора"), (updinstall.revert_ready, "проверка отката"),
                       (updinstall.prev_sweep, "уборка снимка данных"),
                       (updinstall.restart_service, "перезапуск бота")):
        assert _why(call) == f"{what}: служба хоста отказала (unavailable, absent)"


# ── гостевой экземпляр ───────────────────────────────────────────────────────

def test_the_guest_instance_is_refused_before_the_host_service(core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    data = release_tgz()
    for call in (lambda: updinstall.apply(data, sha256=_sha(data)), updinstall.alive, updinstall.commit, updinstall.revert,
                 updinstall.revert_ready, updinstall.prev_sweep, updinstall.restart_service):
        assert _why(call) == updinstall.GUEST_REFUSED
    assert marks.revert_check() == 2
    assert core_inproc.calls == [] and core_inproc.host.events == []


def test_the_guest_cannot_restart_the_bot_of_the_host(services, core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    with pytest.raises(ServiceError, match="гостевой экземпляр"):
        services.restart_bot()
    assert core_inproc.calls == []


# ── служебные команды и перезапуск ───────────────────────────────────────────

def test_the_installer_commands_and_the_restart_go_through_the_host_service(core_inproc):
    updinstall.alive()
    updinstall.commit()
    updinstall.revert()
    assert updinstall.revert_ready() is True
    updinstall.restart_service()
    assert core_inproc.calls == ["update.alive", "update.commit", "update.revert", "update.revert_ready",
                                 "unit.restart"]
    assert core_inproc.installer() == [["__update_guard", "--alive"], ["__update_commit"], ["__update_revert"],
                                       ["__update_revert", "--check"]]
    assert core_inproc.host.commands()[-1] == ("systemctl", "--no-block", "restart", "awg-bot.service")


def test_restart_bot_asks_the_host_service_and_says_its_refusal(services, core_inproc):
    """Перезапуск своей службы — приказом службе хоста без ожидания итога;
    отказ — словами для человека (их покажет общий обработчик), а не сбоем."""
    services.restart_bot()
    assert core_inproc.calls == ["unit.restart"]
    core_inproc.host.on(("systemctl", "--no-block", "restart"), Done(1, "", "Failed to restart awg-bot.service\n"))
    with pytest.raises(ServiceError) as ei:
        services.restart_bot()
    assert str(ei.value) == ("перезапуск бота: служба хоста отказала (failed, restart) — systemctl: "
                             "Failed to restart awg-bot.service")
    from awgbot.bot import errors
    assert errors.spoken(ei.value)


@pytest.mark.parametrize("answer, rc, said", [
    (Done(0, "", ""), 0, False), (Done(2, "", ""), 2, False),
    (Done(1, "", "замок установки занят"), 2, True),
    (ApiError("failed", {"cmd": "awg-bot", "why": "timeout", "tail": ""}), 2, True),
    (ApiError("unavailable", {"cmd": "awg-bot"}), 2, True),
], ids=["ready", "nothing", "refused", "timeout", "absent"])
def test_revert_check_takes_any_refusal_for_nothing_to_revert_to_and_logs_it(core_inproc, caplog, answer, rc, said):
    """Прежнее правило вызывающих: не узнать — «откатиться не на что» (откат на
    месте не начинают); причина теперь в журнале."""
    core_inproc.host.on(CHECK, answer)
    with caplog.at_level("WARNING", logger="awgbot.selfupdate"):
        assert marks.revert_check() == rc
    assert ("проверка отката не удалась" in caplog.text) is said
    if said:
        assert "служба хоста отказала" in caplog.text


# ── вызывающие: apply_update ─────────────────────────────────────────────────

def _release(data: bytes, tag: str = "v9.9.9"):
    return ghrel.Release(tag, ghrel.parse_version(tag), "", "https://assets/tgz", _sha(data),
                           sig_url="https://assets/sig")


def test_apply_update_hands_the_archive_and_its_signature_over_and_sets_pending(services, core_inproc, keys,
                                                                                 monkeypatch):
    data = release_tgz("9.9.9")
    sig = keys.sig(data, version="9.9.9")
    monkeypatch.setattr(ghub, "_request", lambda url, accept: {"https://assets/tgz": data,
                                                                  "https://assets/sig": sig}[url])
    services.apply_update(_release(data), hold="a1b2c3d4")
    assert services.db.get_state("update_pending") == "v9.9.9"
    (unit,) = installer_units(core_inproc.host)
    assert unit.env["AWG_BOT_SIGNED"] == "main" and unit.env["AWG_UPDATE_HOLD"] == "a1b2c3d4"


@pytest.mark.parametrize("case", ["no_sig_asset", "forged", "unit"])
def test_apply_update_refused_by_the_host_service_says_why_and_clears_pending(services, core_inproc, keys,
                                                                             monkeypatch, case):
    """Отказ службы хоста — причина человеку (`UpdateError`), флаг
    `update_pending` снят: ложного «не обновился до X» на следующем старте нет."""
    data = release_tgz("9.9.9")
    sig = keys.sig(data, version="9.9.9", **({"sig": base64.b64encode(bytes(64)).decode()} if case == "forged" else {}))
    monkeypatch.setattr(ghub, "_request", lambda url, accept: {"https://assets/tgz": data,
                                                                  "https://assets/sig": sig}[url])
    release = _release(data)
    if case == "no_sig_asset":
        import dataclasses
        release = dataclasses.replace(release, sig_url=None)
    if case == "unit":
        core_inproc.host.on(("systemd-run",), Done(1, "", "Failed to start transient service unit\n"))
    text = _why(lambda: services.apply_update(release))
    assert text.startswith({"no_sig_asset": "обновление отклонено: у выпуска нет файла подписи",
                            "forged": "обновление отклонено: подпись неверна",
                            "unit": "запуск обновления: служба хоста отказала (failed) — systemd-run"}[case]), text
    assert not services.db.get_state("update_pending"), "флаг ожидания остался после отказа"
    assert services.confirm_applied_update() is None


def test_the_guest_instance_does_not_update_the_host(services, core_inproc, monkeypatch):
    """Гость: `apply_update` — в перечне отказов гостя, до скачивания и до службы хоста."""
    from awgbot.domain.services.reserve import guest
    assert "apply_update" in guest.HOST_ONLY and "fleet_start" in guest.HOST_ONLY
    monkeypatch.setattr(config, "GUEST", True)
    assert services.guest_install_refusals() == []
    monkeypatch.setattr(ghub, "download_asset", lambda r: pytest.fail("гость качает поставку"))
    with pytest.raises(ServiceError, match="На резерве это недоступно"):
        services.apply_update(_release(release_tgz()))
    assert core_inproc.calls == [] and not services.db.get_state("update_pending")


# ── вызывающие: набор сервера ────────────────────────────────────────────────

def test_a_server_step_refused_by_the_host_service_rolls_the_run_back_with_the_reason(fleet, core_inproc, keys,
                                                                                    monkeypatch):
    """Ступень сервера: архив не принят службой хоста — ход откатывается, причина
    у хода — её слова, флага ожидания нет."""
    monkeypatch.setattr(fleet.s, "apply_update", type(fleet.s).apply_update.__get__(fleet.s))
    monkeypatch.setattr(fleet.s, "update_block_reason", lambda release: "")
    data = release_tgz("3.5.0")
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    monkeypatch.setattr(ghub, "download_asset", lambda release: Asset(data))
    fleet.start()
    out = fleet.tick()
    assert out.server == "apply"
    fleet.s.fleet_server_act(out)
    run = fleet.run()
    assert run.get("reason") == {"why": "server_apply_failed", "detail": "no_sig"}, run
    from awgbot.domain.fleet.words import Words
    assert Words().stored(run["reason"]) == "обновление отклонено: у выпуска нет файла подписи", run
    assert not fleet.s.db.get_state("update_pending")
    assert installer_units(core_inproc.host) == []


def test_the_commit_and_the_revert_of_the_server_go_through_the_host_service(fleet, core_inproc, monkeypatch):
    from awgbot.domain.fleet.order import FleetOut
    monkeypatch.setattr(marks, "revert_check", _REAL_CHECK)      # стенд хода подменяет проверку — здесь настоящая
    out = FleetOut()
    out.server = "commit"
    fleet.s.fleet_server_act(out)
    out.server = "revert"
    fleet.s.fleet_server_act(out)
    assert fleet.spawned == [["__update_commit"], ["__update_revert", "--check"], ["__update_revert"]]
    core_inproc.host.on(("systemd-run",), Done(1, "", "Failed to start transient service unit\n"))
    out.server = "commit"
    text = _why(lambda: fleet.s.fleet_server_act(out))
    assert text.startswith("фиксация набора: служба хоста отказала (failed) — systemd-run")


def test_a_server_revert_with_nothing_to_revert_to_fails_the_revert_without_starting_it(fleet, core_inproc,
                                                                                       monkeypatch):
    """Проверка отката не ответила — «откатиться не на что»: откат сервера не
    запускается (он остановил бы сервис и ничего не вернул)."""
    from awgbot.domain.fleet.order import FleetOut
    monkeypatch.setattr(marks, "revert_check", _REAL_CHECK)
    core_inproc.host.on(CHECK, Done(1, "", "замок установки занят"))
    out = FleetOut()
    out.server = "revert"
    fleet.s.fleet_server_act(out)
    assert ["__update_revert"] not in fleet.spawned and fleet.spawned == [["__update_revert", "--check"]]


# ── скачивание: файл подписи ─────────────────────────────────────────────────

def _release_json(tag: str, digest: str, *, sig: bool):
    assets = [{"name": config.UPDATES_ASSET_NAME, "url": f"https://api/assets/{tag}", "digest": f"sha256:{digest}"}]
    if sig:
        assets.append({"name": f"{config.UPDATES_ASSET_NAME}.sig", "url": f"https://api/assets/{tag}.sig",
                       "browser_download_url": f"https://dl/{tag}/awg-bot.tgz.sig", "digest": "sha256:" + "0" * 64})
    return {"tag_name": tag, "body": "", "draft": False, "assets": assets, "name": tag}


def test_the_list_of_releases_carries_the_address_of_the_signature_asset(monkeypatch):
    assert ghfetch.sig_asset_name() == "awg-bot.tgz.sig"
    listing = [_release_json("v1.0.0", "a" * 64, sig=False), _release_json("v1.1.0", "b" * 64, sig=True)]
    monkeypatch.setattr(ghub, "_request", lambda url, accept: json.dumps(listing).encode())
    old, new = ghub.list_releases(fetch_meta=False)
    assert old.sig_url is None, "ассета подписи нет — подписи нет"
    assert new.sig_url == "https://dl/v1.1.0/awg-bot.tgz.sig" and new.asset_url == "https://api/assets/v1.1.0"


def test_the_download_brings_the_signature_next_to_the_archive(monkeypatch):
    """Архив сверяется с digest, подпись — нет (её проверяют ключи поставки);
    нет ассета подписи — подписи нет, и это не отказ агента."""
    data = b"delivery"
    seen = []

    def request(url, accept):
        seen.append(url)
        return {"https://a/tgz": data, "https://a/sig": b'{"v":1}'}[url]
    monkeypatch.setattr(ghub, "_request", request)
    signed = ghrel.Release("v1.0.0", (1, 0, 0), "", "https://a/tgz", _sha(data), sig_url="https://a/sig")
    got = ghub.download_asset(signed)
    assert got == data and isinstance(got, bytes) and got.sig == b'{"v":1}'
    assert seen == ["https://a/tgz", "https://a/sig"]
    import dataclasses
    plain = ghub.download_asset(dataclasses.replace(signed, sig_url=None))
    assert plain == data and plain.sig == b""


def test_a_signature_that_did_not_download_stops_the_update_as_a_network_failure(monkeypatch):
    data = b"delivery"

    def request(url, accept):
        if url.endswith("sig"):
            raise ghrel.UpdateError("GitHub не ответил")
        return data
    monkeypatch.setattr(ghub, "_request", request)
    with pytest.raises(ghrel.UpdateError, match="GitHub не ответил"):
        ghub.download_asset(ghrel.Release("v1.0.0", (1, 0, 0), "", "https://a/tgz", _sha(data),
                                               sig_url="https://a/sig"))


def test_the_signature_address_survives_the_saved_list_of_releases(services, monkeypatch):
    """Цель набора берётся из сохранённого списка выпусков: без адреса подписи
    в нём хост с ключами не поставил бы ни один выпуск."""
    import dataclasses
    monkeypatch.setattr(config, "INSTALLED_VERSION", "3.4.0")
    signed = dataclasses.replace(rel("v3.5.0", both=True), sig_url="https://dl/v3.5.0/awg-bot.tgz.sig")
    services.agent.updates_self.store([rel("v3.4.0", both=True), signed, rel("v3.6.0", both=True)], {})
    back = {r.tag: r.sig_url for r in services._update_cached_releases()}
    assert back["v3.5.0"] == "https://dl/v3.5.0/awg-bot.tgz.sig" and back["v3.6.0"] is None


@pytest.mark.parametrize("raw, want", [(None, ""), (b"", ""), (b'{"v":1}', '{"v":1}'), ('{"v":1}', '{"v":1}'),
                                       (b"x" * verify.SIG_MAX, "x" * verify.SIG_MAX),
                                       (b"x" * (verify.SIG_MAX + 1), "?"), (b"\xff", "�")])
def test_the_signature_file_becomes_the_text_of_the_call(raw, want):
    """Что пришло с GitHub, уходит службе хоста как есть; длиннее предела и не
    ASCII — заведомо негодным текстом: решает она, а не агент."""
    assert updinstall.sig_text(raw) == want
    with pytest.raises(verify.Refused):
        verify.parse(b"?")
