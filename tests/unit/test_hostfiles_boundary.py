"""Граница: конфиги AWG и выданные шлюзовые стороны линков читает служба хоста.

Каталоги `/etc/amnezia/amneziawg` и `/root` остаются root, а процесс приложения
перестаёт им быть: прямое чтение там отказывает (`EACCES`), и под `except
OSError` отказ становится «файла нет» — таблица файервола без портов, копия без
линков. Сторож — по разбору кода вне `awgbot/core`: вызов чтения файловой
системы (`open`, `read_text`, `stat`, `glob`, `exists`, …), в аргументах
которого стоит путь каталога AWG (`AWG_DIR`, `config.CONF_PATH`, `PSK_PATH`,
`GW_LINK_CONF`, `GW_CONF_DIR`), и строка с путём `/root/gw-` (не описание).

Что так читает сегодня, — закрытый перечень `ALLOWED` с причиной; он сверяется с
деревом в обе стороны: новый вызов — провал, место, переставшее читать само, из
перечня снимается. Это растяжка против невнимательности: путь, собранный в
другом модуле и переданный параметром, разбор не видит.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "awgbot"
NAMES = frozenset({"AWG_DIR", "PSK_PATH", "GW_LINK_CONF", "GW_CONF_DIR"})
CONF_OWNERS = frozenset({"config", "cfg", "_c"})        # `config.CONF_PATH` — конфиг интерфейса сервера
READS = frozenset({"open", "read_text", "read_bytes", "stat", "lstat", "glob", "rglob", "exists", "lexists", "isfile",
                   "listdir", "scandir", "iterdir", "read_file", "read_local", "copy_file"})
SIDE = "/root/gw-"

# файл → причина: что и почему этот модуль ещё читает сам
ALLOWED = {
    "awgbot/agent/gw/channel/session.py": "шлюз: ключ канала из своего конфига линка — со сторонами шлюза",
    "awgbot/runtime/linkclient/__init__.py": "шлюз: есть ли свой конфиг линка",
    "awgbot/infra/gwguard/unit.py": "шлюз: конфиг аплинка обвязки",
    "awgbot/runtime/preflight.py": "гостевой экземпляр — свой конфиг в зоне; шлюз — есть ли конфиг линка",
    "awgbot/infra/awg/iface_zone.py": "гостевой экземпляр: свои конфиги и общий ключ в зоне",
    "awgbot/infra/awg/server.py": "гостевой экземпляр: конфиг клона в зоне",
    "awgbot/infra/hostfiles.py": "гостевой экземпляр: свои файлы в зоне (к службе хоста хоста он не ходит)",
    "awgbot/infra/awg/params.py": "установщик: топология сервера до запуска служб, от root",
    "awgbot/infra/routing/rfpeer.py": "время правки конфига линка пары: штамп пересоздания линка",
    "awgbot/domain/services/agentports_slots_link.py": "есть ли конфиг линка слота — наличием",
    # путь, а не чтение: по нему читает `hostfiles.text` — у службы хоста
    "awgbot/domain/services/gateway_link/linki1.py": "путь выданной стороны линка для `hostfiles.text`",
    "awgbot/domain/services/gateway_link/rekey.py": "пути новых ключей обеих сторон для `hostfiles.text`",
}


def _docstrings(tree: ast.AST) -> set[int]:
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                out.add(id(first.value))
    return out


def _names_host_dir(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and n.id in NAMES:
            return True
        if isinstance(n, ast.Attribute) and (n.attr in NAMES or (
                n.attr == "CONF_PATH" and isinstance(n.value, ast.Name) and n.value.id in CONF_OWNERS)):
            return True
    return False


def host_reads(source: str) -> list[int]:
    """Строки чтений каталога AWG и строк с путём выданной стороны линка."""
    tree = ast.parse(source)
    docs = _docstrings(tree)
    found: set[int] = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str) and SIDE in node.value
                and id(node) not in docs):
            found.add(node.lineno)
        if isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if name in READS and any(_names_host_dir(a) for a in (f, *node.args)):
                found.add(node.lineno)
    return sorted(found)


def _tree() -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for path in sorted(PKG.rglob("*.py")):
        rel = str(path.relative_to(ROOT))
        if rel.startswith("awgbot/core/"):
            continue
        lines = host_reads(path.read_text(encoding="utf-8"))
        if lines:
            out[rel] = lines
    return out


def test_host_config_reads_outside_the_host_service_are_only_the_listed():
    found = _tree()
    fresh = {k: v for k, v in found.items() if k not in ALLOWED}
    assert not fresh, ("чтение конфига AWG или выданной стороны линка мимо службы хоста — через "
                       "awgbot/infra/hostfiles.py:\n" + "\n".join(f"{k}: строки {v}" for k, v in fresh.items()))
    gone = sorted(set(ALLOWED) - set(found))
    assert not gone, f"место больше не читает само — сними из перечня: {gone}"


def test_the_guard_sees_what_it_is_for():
    """Сторож сторожа: прямые чтения ловятся, описание и путь в другом каталоге — нет."""
    bad = ("from awgbot.common import config\n"
           "open(f'{config.AWG_DIR}/awglink.conf')\n"
           "Path(config.CONF_PATH).read_text()\n"
           "x = f'/root/gw-{link}.conf'\n"
           "os.path.exists(os.path.join(config.AWG_DIR, 'a.conf'))\n")
    assert host_reads(bad) == [2, 3, 4, 5]
    fine = ('"""Сторона — /root/gw-<линк>.conf."""\n'
            "open(CONF_PATH)\n"                              # конфиг резолвера модуля, не каталог AWG
            "open(path)\n")
    assert host_reads(fine) == []
