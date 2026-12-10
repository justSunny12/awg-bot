"""install/awg-server-init.sh над готовым конфигом с хуками: называет ключи, которых собранный службой хоста конфиг
не несёт (без значений), и где будет прежний файл, — и идёт дальше: только предупреждает, ни о чём не спрашивает.
Путь прежнего файла в скрипте — тот, куда его кладёт служба хоста. Прогоном скрипта на временном каталоге
awg-quick, как `test_server_init_script.py`.

Цена ошибки: установка поверх стороннего сервера молча снимает его `PostUp` с маскарадом — после первой записи
службы хоста и перезагрузки у пользователей нет интернета; вопрос, чей вывод установщик глушит, вешает установку;
предупреждение называет путь, где файла не будет.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from awgbot.core.iface._res import PREV
from awgbot.core.os.base import Paths

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "install" / "awg-server-init.sh"
HOOK = "iptables -t nat -A POSTROUTING -j MASQUERADE"
BODY = ("[Interface]\nAddress = 10.8.1.1/24\nListenPort = 43125\nPrivateKey = DUMMY\n"
        f"postup = {HOOK}\nDNS = 192.0.2.53\nTable = off\nPostDown = {HOOK}-down\n# PreUp = закомментирован\n"
        "\n[Peer]\nPublicKey = DUMMY\nAllowedIPs = 10.8.1.2/32\nSaveConfig = true\n")


def _env(tmp_path: Path, body: str) -> tuple[dict[str, str], Path]:
    quick = tmp_path / "amneziawg"
    quick.mkdir(exist_ok=True)
    conf = quick / "awg0.conf"
    conf.write_text(body, encoding="utf-8")
    return {"PATH": "/usr/bin:/bin", "AWG_IF": "awg0", "AWG_QUICK_DIR": str(quick)}, conf


def _run(tmp_path: Path, body: str, mode: str = "--read") -> subprocess.CompletedProcess:
    env, _ = _env(tmp_path, body)
    return subprocess.run(["bash", str(SCRIPT), mode], env=env, capture_output=True, text=True, timeout=30,
                          stdin=subprocess.DEVNULL, start_new_session=True)


def _kv(out: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def test_the_keys_are_named_and_the_topology_still_printed(tmp_path):
    cp = _run(tmp_path, BODY)
    assert cp.returncode == 0, cp.stderr
    assert _kv(cp.stdout).get("CREATED") == "0" and _kv(cp.stdout).get("LISTEN_PORT") == "43125"
    named = [ln for ln in cp.stderr.splitlines() if "postup" in ln]
    assert named and all(k in named[0] for k in ("DNS", "Table", "PostDown")), cp.stderr
    assert "PreUp" not in named[0] and "SaveConfig" not in named[0], "комментарий или ключ пира названы ключом"
    assert "/var/lib/awg-core/iface-prev/awg0.conf" in cp.stderr, "не сказано, где будет прежний файл"
    assert HOOK not in cp.stderr and "192.0.2.53" not in cp.stderr, "значение строки в предупреждении"
    assert all("=" in ln for ln in cp.stdout.splitlines()), "предупреждение ушло в вывод KEY=VALUE"


def test_the_plan_only_warns(tmp_path):
    cp = _run(tmp_path, BODY, "--plan")
    assert cp.returncode == 0 and "iface-prev" in cp.stderr, cp.stderr


def test_a_conf_without_hooks_is_read_silently(tmp_path):
    cp = _run(tmp_path, "[Interface]\nAddress = 10.8.1.1/24\nListenPort = 43125\nPrivateKey = DUMMY\n")
    assert cp.returncode == 0 and "iface-prev" not in cp.stderr, cp.stderr


def test_a_refusal_on_input_does_not_stop_it(tmp_path):
    """Предупреждение ни о чём не спрашивает: «n» на вводе — не отказ, конфиг прочитан, файл не тронут."""
    env, conf = _env(tmp_path, BODY)
    cp = subprocess.run(["bash", str(SCRIPT), "--read"], env=env, capture_output=True, text=True, timeout=30,
                        input="n\n", start_new_session=True)
    assert cp.returncode == 0 and _kv(cp.stdout).get("CREATED") == "0", cp.stderr
    assert conf.read_text(encoding="utf-8") == BODY


def test_the_previous_file_path_is_where_the_host_service_puts_it():
    found = re.search(r'^PREV_DIR="([^"]+)"', SCRIPT.read_text(encoding="utf-8"), re.M)
    assert found, "в скрипте нет пути прежнего файла"
    assert found.group(1) == f"{Paths().state}/{PREV}", "путь прежнего файла в скрипте разошёлся со службой хоста"
