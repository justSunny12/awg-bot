"""Перечень библиотек выпуска (requirements.lock) и вызовы pip в продукте.

Перечень — единственное, по чему собирается окружение: строка без хеша, пакет вне диапазона
requirements.txt или условие, которого у Linux не бывает, всплыли бы только на хосте."""
from __future__ import annotations

import re
from pathlib import Path

from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[2]
_LINUX = [{"sys_platform": "linux", "platform_system": "Linux", "os_name": "posix", "platform_machine": m,
           "python_version": "3.12", "python_full_version": "3.12.3", "implementation_name": "cpython",
           "platform_python_implementation": "CPython"} for m in ("x86_64", "aarch64")]
_ENTRY = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<ver>[^\s;]+)(?:\s*;\s*(?P<marker>[^-][^\n]*?))?"
                    r"(?P<hashes>(?:\s+--hash=\S+)*)$")


def _logical(text: str) -> list[str]:
    """Строки файла с продолжениями через обратную черту — одной строкой; комментарии прочь."""
    joined = re.sub(r"\\\n", " ", text)
    return [ln.split(" #")[0].strip() for ln in joined.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def _lock() -> dict[str, tuple[Version, str | None]]:
    out: dict[str, tuple[Version, str | None]] = {}
    for line in _logical((ROOT / "requirements.lock").read_text(encoding="utf-8")):
        m = _ENTRY.match(line)
        assert m, f"строка перечня не по форме имя==версия --hash=…: {line[:80]}"
        hashes = m["hashes"].split()
        assert hashes and all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", h) for h in hashes), m["name"]
        name = canonicalize_name(m["name"])
        assert name not in out, f"{name} в перечне дважды"
        out[name] = (Version(m["ver"]), m["marker"])
    return out


def test_every_lock_line_is_a_pinned_version_with_hashes():
    assert _lock()


def test_every_direct_requirement_is_in_the_lock_within_its_range():
    lock = _lock()
    for line in _logical((ROOT / "requirements.txt").read_text(encoding="utf-8")):
        req = Requirement(line)
        name = canonicalize_name(req.name)
        assert name in lock, f"{req.name} нет в перечне"
        assert req.specifier.contains(lock[name][0], prereleases=True), f"{req.name} {lock[name][0]} вне {req.specifier}"


def test_no_lock_entry_is_conditional_on_what_linux_never_is():
    off = [n for n, (_, marker) in _lock().items()
           if marker and not any(Marker(marker).evaluate(env) for env in _LINUX)]
    assert not off, f"пакеты, которых Linux не поставит: {off}"


def _pip_calls(path: Path) -> list[str]:
    return [ln for ln in _logical(path.read_text(encoding="utf-8")) if re.search(r"\bpip3?\b[^\n]*\binstall\b", ln)
            and not ln.startswith(("log ", "warn ", "die ", "ok "))]


def test_every_product_pip_install_follows_the_lock():
    scripts = [ROOT / "awg-bot.sh", *sorted((ROOT / "install").glob("*.sh")), *sorted((ROOT / "install" / "lib").glob("*.sh"))]
    calls = {p.relative_to(ROOT).as_posix(): _pip_calls(p) for p in scripts}
    found = [(name, c) for name, cs in calls.items() for c in cs]
    assert found, "в продукте не нашлось ни одного pip install — сторож ищет не то"
    for name, call in found:
        assert "--require-hashes" in call and "--only-binary=:all:" in call and " -r " in call, (name, call)
        assert "--upgrade" not in call and "--timeout 10" in call, (name, call)
    assert not [n for n, cs in calls.items() if n.startswith("install/lib/upgrade42") and cs], \
        "перенос с 4.2 собирает окружение своими строками pip"
