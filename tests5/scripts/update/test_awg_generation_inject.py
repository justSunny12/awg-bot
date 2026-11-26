"""awg-bot.sh и install/lib/update.sh: значения из файлов, которые пишет бот,
до арифметики и команд — только по форме.

bash в `$(( … ))` и в `[[ a -gt b ]]` разбирает значение переменной как
выражение, и `x[$(cmd)]` выполняет подстановку команды. Источники — файл
состояния `/etc/awg-bot/awg.state` (его пишет бот) и app.yaml.

Цена ошибки: `AWG_GENERATION_APPLIED=x[$(…)]` — команда от root при каждом
обновлении основной роли и при уборке прежних сборок ядра (её зовут бот,
таймер, ExecStartPre); `subnet_prefix: "10.x[$(…)].1"` — то же при смене
поколения AWG; имя интерфейса не по форме — `systemctl enable` чужого юнита
на автозагрузку.

Функции идут из настоящего awg-bot.sh (с частями install/lib) с настоящими
помощниками; скрипты поставки и systemctl — подставные с журналом.
"""
from __future__ import annotations

import os
import subprocess

import pytest

from tests5.kit.shell import flat
from tests5.kit.shell import fake_cmd
from tests5.scripts.install.test_awg_kernel_manifest import _APP_YAML, _bot_func, _run_bot_func

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("applied", ["x[$(touch {p}/pwn)]", "2;touch {p}/pwn", "two", "1e3", "-1"])
def test_a_generation_that_is_not_a_number_is_skipped_with_a_warning(tmp_path, applied):
    work = tmp_path / "w"
    proc, state, app, journal = _run_bot_func(work, "ensure_awg_generation", lock_gen="3",
                                              applied=applied.format(p=tmp_path), app_yaml=_APP_YAML)
    assert proc.returncode == 0 and "ДОШЛИ" in proc.stdout, proc.stdout + proc.stderr
    assert not (tmp_path / "pwn").exists(), "значение из файла состояния исполнилось командой"
    assert "AWG_GENERATION_APPLIED не число — проверка поколения AmneziaWG пропущена" in proc.stdout, proc.stdout
    assert "INIT" not in journal and "AWG_GENERATION_TARGET" not in state, journal


@pytest.mark.parametrize("key, value, why", [
    ("subnet_prefix", "10.x[$(touch {p}/pwn)].1", "subnet_prefix в настройках не по форме"),
    ("subnet_prefix", "10.8", "subnet_prefix в настройках не по форме"),
    ("subnet_prefix", "10.8.1.0", "subnet_prefix в настройках не по форме"),
    ("interface", "awg0;touch {p}/pwn", "имя интерфейса в настройках не по форме"),
    ("interface", "-awg0", "имя интерфейса в настройках не по форме"),
    ("conf_dir", "/etc/amnezia/../x", "каталог конфигов AWG в настройках не по форме"),
    ("conf_dir", "/etc/amnezia/a b", "каталог конфигов AWG в настройках не по форме"),
    ("conf_dir", "/etc/$(touch {p}/pwn)", "каталог конфигов AWG в настройках не по форме"),
], ids=lambda v: v[:20])
def test_settings_out_of_shape_leave_the_second_interface_down(tmp_path, key, value, why):
    """Смена поколения с настройками не по форме: предупреждение, второй
    интерфейс не поднимается, ничего не исполнено, файл состояния цел."""
    value = value.format(p=tmp_path)
    app = {"subnet_prefix": _APP_YAML.replace('subnet_prefix: "10.8.1"', f'subnet_prefix: "{value}"'),
           "interface": _APP_YAML.replace('interface: "awg0"', f'interface: "{value}"'),
           "conf_dir": _APP_YAML.replace('conf_dir: "__AWG_DIR__"', f'conf_dir: "{value}"')}[key]
    proc, state, _app, journal = _run_bot_func(tmp_path / "w", "ensure_awg_generation", lock_gen="3",
                                               applied="2", app_yaml=app)
    assert proc.returncode == 0 and "ДОШЛИ" in proc.stdout, proc.stdout + proc.stderr
    assert why in proc.stdout and "переезд придётся настроить вручную" in proc.stdout, proc.stdout
    assert not (tmp_path / "pwn").exists(), "значение из настроек исполнилось командой"
    assert "INIT" not in journal and "AWG_GENERATION_TARGET" not in state, journal


def test_a_lawful_generation_change_still_raises_the_second_interface(tmp_path):
    proc, state, app, journal = _run_bot_func(tmp_path, "ensure_awg_generation", lock_gen="3", applied="2",
                                              app_yaml=_APP_YAML)
    assert proc.returncode == 0 and "INIT awg1 10.9.1 " in journal, proc.stdout + journal
    assert "AWG_GENERATION_TARGET=3" in state


@pytest.mark.parametrize("applied, lock_gen", [("x[$(touch {p}/pwn)]", "2"), ("2", "x[$(touch {p}/pwn)]"),
                                               ("two", "2"), ("2", "3;x")])
def test_prune_keeps_the_old_build_when_a_generation_is_not_a_number(tmp_path, applied, lock_gen):
    """Уборка прежних сборок ядра: поколение не число — сборка оставлена (путь
    назад по испорченному файлу не убирается), команда не исполнена."""
    proc, _s, _a, journal = _run_bot_func(tmp_path / "w", "prune_old_kernel_builds", lock_gen=lock_gen.format(p=tmp_path),
                                          applied=applied.format(p=tmp_path), app_yaml=_APP_YAML)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (tmp_path / "pwn").exists(), "значение исполнилось командой"
    assert "KERNEL prune" not in journal, journal
    assert "поколение в файле состояния не число" in proc.stdout, proc.stdout


# ── автозагрузка интерфейса ──────────────────────────────────────────────────
def _autostart(tmp_path, iface: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    script = flat()
    conf = tmp_path / "conf"; conf.mkdir()
    (conf / "app.yaml").write_text(f'role: "client"\nawg:\n  interface: "{iface}"\n', encoding="utf-8")
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    log = tmp_path / "systemctl.log"
    fake_cmd(bin_dir / "systemctl", f'echo "systemctl $*" >> "{log}"\n'
                                    '[ "$1" = list-unit-files ] && echo "awg-quick@.service enabled"\n'
                                    '[ "$1" = is-enabled ] && echo disabled\nexit 0\n')
    prog = "\n".join([
        'ok(){ printf "[ok] %s\\n" "$*"; }', 'warn(){ printf "[warn] %s\\n" "$*"; }',
        f'CONF_DIR="{conf}"', 'SERVICE=awg-bot', "sbin_copies(){ :; }", "sbin_copy_sync(){ return 2; }",
        _bot_func(script, "yaml_get"), _bot_func(script, "install_role"), _bot_func(script, "is_gateway_role"),
        _bot_func(script, "ensure_host_autostart"), "ensure_host_autostart",
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True,
                       env=dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}"))
    return r, log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.mark.parametrize("iface", ["awg0;touch pwn", "awg0 nginx", "-awg0", "a" * 16, "../x"])
def test_an_interface_name_out_of_shape_is_not_enabled(tmp_path, iface):
    r, calls = _autostart(tmp_path, iface)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "имя интерфейса AWG в настройках не по форме — автозагрузка не тронута" in r.stdout, r.stdout
    assert not [c for c in calls if "awg-quick@" in c], calls


def test_a_good_interface_is_enabled(tmp_path):
    r, calls = _autostart(tmp_path, "awg0")
    assert "systemctl enable awg-quick@awg0" in calls, calls
