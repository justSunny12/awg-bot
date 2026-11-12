"""Unit: функции infra/awg/ с подменённым вводом-выводом — запуском программ
зоны гостя (`infra/zonexec._spawn`) и файлами. Фиксируем и разбор вывода, и
КОМАНДЫ (валидация + конструкция).

Эти тесты НЕ используют fake_awg (он подменяет весь модуль) — работаем с
настоящими функциями awg, мокая только низкоуровневый ввод-вывод.

Интерфейс (пиры, параметры, состояние) в обычном режиме исполняет core — его
тесты в tests/unit/test_awg_iface_core.py; прежний путь, которым его делает
гостевой экземпляр, — tests/unit/test_awg_iface_zone.py.
"""
import os
import stat
import subprocess

import pytest

from awgbot.common import config
from awgbot.infra import awg, zonexec
from tests.zonekit import ZoneRuns

pytestmark = pytest.mark.unit

_VALID_PUB = "A" * 43 + "="            # проходит _RE_PUBKEY


# ── валидация ────────────────────────────────────────────────────────────────
def test_validate_key_ok_and_bad():
    assert awg._validate_key(_VALID_PUB) == _VALID_PUB
    with pytest.raises(awg.AwgError):
        awg._validate_key("not-a-key")


def test_validate_ip_ok_and_bad():
    assert awg._validate_ip("10.8.0.5") == "10.8.0.5"
    for bad in ("10.8.0", "999.1.1.1", "abc"):
        with pytest.raises(awg.AwgError):
            awg._validate_ip(bad)


# ── чтение файлов ────────────────────────────────────────────────────────────
def test_read_file_decodes(tmp_path):
    (tmp_path / "x").write_bytes(b"hello \xff world")
    assert "hello" in awg.read_file(str(tmp_path / "x"))


def test_file_reads_and_writes_run_no_program(tmp_path, monkeypatch):
    """Файлы зоны читаются, пишутся и копируются кодом: ни одного запуска программы."""
    monkeypatch.setattr(config, "GUEST", True)
    zone = ZoneRuns(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"запуск программы: {a}"))
    path = tmp_path / "awg0.conf"
    awg.write_file(str(path), "[Interface]\n")
    assert awg.read_file(str(path)) == "[Interface]\n"
    awg.copy_file(str(path), str(path) + ".bak")
    assert (tmp_path / "awg0.conf.bak").read_text(encoding="utf-8") == "[Interface]\n"
    with pytest.raises(awg.AwgError):
        awg.read_file(str(tmp_path / "nope.conf"))
    assert zone.runs == []


def test_a_copy_like_cp_keeps_the_target_and_takes_the_source_mode_for_a_new_file(tmp_path):
    """Как `cp` без ключей: новая копия конфига с закрытым ключом — с правами
    источника (не читаема всем), существующая — тот же файл (inode) и её права."""
    src = tmp_path / "awg0.conf"
    src.write_text("A\n", encoding="utf-8")
    os.chmod(src, 0o600)
    awg.copy_file(str(src), str(src) + ".bak")
    bak = tmp_path / "awg0.conf.bak"
    assert stat.S_IMODE(bak.stat().st_mode) == 0o600
    os.chmod(bak, 0o640)
    inode = bak.stat().st_ino
    src.write_text("BB\n", encoding="utf-8")
    awg.copy_file(str(src), str(bak))
    assert bak.read_text(encoding="utf-8") == "BB\n"
    assert bak.stat().st_ino == inode and stat.S_IMODE(bak.stat().st_mode) == 0o640


# ── блокировки ───────────────────────────────────────────────────────────────
# Сами блокировки исполняет core: их тесты — tests/unit/test_awg_blocks_core.py.
def test_block_ip_rejects_bad_ip(monkeypatch):
    with pytest.raises(awg.AwgError):
        awg.block_ip("nope")


# ── ключи ────────────────────────────────────────────────────────────────────
def _no_process(monkeypatch):
    def boom(*a, **k):
        pytest.fail(f"генерация ключей запустила процесс: {a}")
    monkeypatch.setattr(zonexec, "_spawn", boom)
    monkeypatch.setattr(subprocess, "run", boom)


def test_gen_keypair_is_a_real_pair_made_without_a_process(monkeypatch, core_inproc):
    """Пара считается в самом процессе: ни `awg genkey`, ни core. Формат —
    прежний: (закрытый, открытый), base64 от 32 байт, открытый выводится из
    закрытого той же математикой, что `awg pubkey`."""
    import base64

    from awgbot.util import wgkeys
    _no_process(monkeypatch)
    priv, pub = awg.gen_keypair()
    for key in (priv, pub):
        assert awg._validate_key(key) == key and len(base64.b64decode(key, validate=True)) == 32
    assert wgkeys.pubkey_of(priv) == pub != priv
    assert awg.gen_keypair() != (priv, pub), "вторая пара — другая"
    assert core_inproc.calls == [], core_inproc.calls


def test_gen_keypair_in_guest_mode_needs_neither_core_nor_a_process(monkeypatch, core_inproc):
    """Гостевой экземпляр выдаёт ключи новых устройств так же, сам."""
    from awgbot.util import wgkeys
    monkeypatch.setattr(config, "GUEST", True)
    _no_process(monkeypatch)
    priv, pub = awg.gen_keypair()
    assert wgkeys.pubkey_of(priv) == pub
    assert core_inproc.calls == [], core_inproc.calls


def test_pubkey_of(monkeypatch):
    """Открытый ключ гостя — в процессе, без программы (векторы — test_awg_pubkey_inproc)."""
    zone = ZoneRuns(monkeypatch)
    priv, pub = awg.gen_keypair()
    assert awg.pubkey_of(priv) == pub
    assert zone.runs == [], "ради ключа запущена программа"


# ── приватный ключ сервера не должен светиться на диске ──────────────────────

@pytest.mark.parametrize("syncconf_rc", [0, 1], ids=["applied", "refused"])
def test_apply_config_does_not_use_a_predictable_tmp_path(monkeypatch, tmp_path, syncconf_rc):
    """В распакованном конфиге лежит ПРИВАТНЫЙ КЛЮЧ СЕРВЕРА.

    Файл в общем /tmp с обычной маской был бы читаем всеми, а предсказуемое имя
    там же открывает подмену симлинком: временный файл — в каталоге конфигов,
    0600, своё имя на каждый вызов, и убирается при любом исходе.
    """
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONF_PATH", str(tmp_path / "awg0.conf"))
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    seen = []

    def syncconf(args, stdin):
        tmp = args[3]
        seen.append((tmp, stat.S_IMODE(os.stat(tmp).st_mode), open(tmp, "rb").read()))
        return (syncconf_rc, b"", b"bad")
    (tmp_path / "awg0.conf").write_text("[Interface]\nAddress = 10.8.1.1/24\nPrivateKey = K\n", encoding="utf-8")
    zone = ZoneRuns(monkeypatch).on(("awg", "syncconf"), syncconf)    # срез расширений awg-quick — кодом
    if syncconf_rc:
        with pytest.raises(awg.AwgError):
            awg.apply_config()
    else:
        awg.apply_config()
    [(tmp, mode, text)] = seen
    assert os.path.dirname(tmp) == str(tmp_path) and os.path.basename(tmp).startswith(".strip."), tmp
    assert mode == 0o600, "файл с ключом создан читаемым не только владельцем"
    assert text == b"[Interface]\nPrivateKey = K\n\n"
    assert zone.argv() == [("awg", "syncconf", "awg0", tmp)]
    assert [p.name for p in tmp_path.iterdir()] == ["awg0.conf"], "файл обязан убираться в любом исходе"


def test_shell_scripts_quote_config_paths(monkeypatch):
    """Пути приходят из yaml, который правят руками.

    Пробел или точка с запятой в awg_dir без кавычек превратились бы в
    исполнение произвольной команды от root.
    """
    import pathlib
    src = "\n".join(f.read_text(encoding="utf-8")
                    for f in sorted(pathlib.Path(awg.__file__).parent.glob("*.py")))
    for bad in ('cat > {path}', 'cat {config.CONF_PATH};',
                'strip {config.CONF_PATH}'):
        assert bad not in src, f"незакавыченный путь в shell-строке: {bad}"


# ── адресация по интерфейсу (переезд профилей) ───────────────────────────────

def test_iface_of_resolves_empty_to_default():
    """Пустое значение — это «интерфейс по умолчанию», а не «неизвестно».

    На конвенции держится миграция БД без бэкфилла: старые строки хранят пустую
    строку и продолжают работать. Разрешать её обязана одна функция, иначе
    трактовка расползётся по вызовам и однажды разойдётся.
    """
    from awgbot.common import config
    assert awg.iface_of(None) == config.AWG_INTERFACE
    assert awg.iface_of("") == config.AWG_INTERFACE
    assert awg.iface_of("awg1") == "awg1"


def test_conf_path_keeps_default_override(monkeypatch):
    """У дефолтного интерфейса путь берётся из config.CONF_PATH, а не собирается
    по шаблону: боевой конфиг может лежать не там, где подсказывает имя, и
    сборка «по шаблону» увела бы бота от живого файла."""
    from awgbot.common import config
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "AWG_DIR", "/opt/awg")
    monkeypatch.setattr(config, "CONF_PATH", "/etc/elsewhere/awg0.conf")
    assert awg.conf_path() == "/etc/elsewhere/awg0.conf"
    assert awg.conf_path("awg0") == "/etc/elsewhere/awg0.conf"
    assert awg.conf_path("awg1") == "/opt/awg/awg1.conf"


