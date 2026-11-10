"""Unit: exec-обёртки infra/awg/ (seam.py) с замоканными примитивами (_exec/_exec_sh/
_exec_i/_run). Фиксируем и разбор вывода, и КОМАНДЫ (валидация + конструкция).

Эти тесты НЕ используют fake_awg (он подменяет весь модуль) — работаем с
настоящими функциями awg, мокая только низкоуровневый ввод-вывод.

Интерфейс (пиры, параметры, состояние) в обычном режиме исполняет core — его
тесты в tests/unit/test_awg_iface_core.py; прежний путь, которым его делает
гостевой экземпляр, — tests/unit/test_awg_iface_zone.py.
"""
import subprocess

import pytest

from awgbot.common import config
from awgbot.infra import awg

pytestmark = pytest.mark.unit

_VALID_PUB = "A" * 43 + "="            # проходит _RE_PUBKEY


def _cp(stdout=b"", returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=b"")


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
def test_read_file_decodes(monkeypatch):
    monkeypatch.setattr(awg, "_exec", lambda args, **k: _cp(b"hello \xff world"))
    assert "hello" in awg.read_file("/x")


# ── блокировки ───────────────────────────────────────────────────────────────
# Сами блокировки исполняет core: их тесты — tests/unit/test_awg_blocks_core.py.
def test_block_ip_rejects_bad_ip(monkeypatch):
    with pytest.raises(awg.AwgError):
        awg.block_ip("nope")


# ── ключи ────────────────────────────────────────────────────────────────────
def _no_process(monkeypatch):
    def boom(*a, **k):
        pytest.fail(f"генерация ключей запустила процесс: {a}")
    for prim in ("_exec", "_exec_sh", "_exec_i", "_run"):
        monkeypatch.setattr(awg, prim, boom)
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
    monkeypatch.setattr(awg, "_exec_i", lambda args, input_data, **k: _cp(b"DERIVEDPUB\n"))
    assert awg.pubkey_of("somepriv") == "DERIVEDPUB"


# ── приватный ключ сервера не должен светиться на диске ──────────────────────

def test_apply_config_does_not_use_a_predictable_tmp_path(monkeypatch):
    """В распакованном конфиге лежит ПРИВАТНЫЙ КЛЮЧ СЕРВЕРА.

    Редирект в общий /tmp создал бы файл с обычной маской, читаемой всеми, а
    предсказуемое имя там же открывает подмену симлинком.
    """
    seen = {}
    monkeypatch.setattr(awg, "_exec_sh", lambda s, *a, **k: seen.update(s=s, args=a))
    awg.apply_config()
    script = seen["s"]

    # каталог временного файла — первым аргументом сценария (mktemp "$1/…"): каталог конфигов
    assert '"$1/.strip.' in script and seen["args"][0] == str(config.AWG_DIR), seen
    assert "/tmp/" not in script and not seen["args"][0].startswith("/tmp"), \
        "временный файл с ключом не должен жить в /tmp"
    assert "umask 077" in script, "без umask файл создастся читаемым всеми"
    assert "mktemp" in script, "фиксированное имя открывает подмену симлинком"
    assert "rm -f" in script, "файл обязан убираться в любом исходе"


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


