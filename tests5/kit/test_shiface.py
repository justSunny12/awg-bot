"""Самопроверка разбора вызовов скриптов службой хоста (`shiface.core_uses`, `shhelpers`).

Цена ошибки: разбор, который не видит режима, переданного через помощника, делает сторож
стыка красным без причины — и его чинят записью в обход; разбор, который принимает за режим
любую строку у вызова помощника или вызов метода, не зовущего скрипт, делает сторож зелёным
при режиме, которого у скрипта нет, — и тот падает «неизвестным аргументом» на хосте.
"""
from __future__ import annotations

import re
import textwrap
from pathlib import Path
from typing import Callable

import pytest

from tests5.kit import shiface as S

SCRIPTS = {"x-dash.sh": "x-dash.sh", "x-word.sh": "x-word.sh"}
STYLES = {"x-dash.sh": "dash", "x-word.sh": "word"}

Put = Callable[[str, str], Path]


@pytest.fixture
def put(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Put:
    """Модуль подложенного пакета под временным корнем: разбор импортирует его по имени."""
    name = "shif_" + re.sub(r"\W", "_", tmp_path.name)
    (tmp_path / name).mkdir()
    (tmp_path / name / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(S, "ROOT", tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))

    def write(mod: str, text: str) -> Path:
        path = tmp_path / name / f"{mod}.py"
        path.write_text("from __future__ import annotations\n" + textwrap.dedent(text).replace("PKG", name),
                        encoding="utf-8")
        return path
    return write


def _use(path: Path, script: str, default: str | None = None) -> S.CoreUse:
    return S.core_uses(path, SCRIPTS, STYLES, default, set()).get(script, S.CoreUse())


def test_a_mode_in_an_unpacked_list_built_in_the_same_function_is_seen(put):
    path = put("setup", """
        SCRIPT = "/usr/local/sbin/x-word.sh"

        def install(host, addr):
            args = ["install", addr]
            return host.run([SCRIPT, *args])
    """)
    use = _use(path, "x-word.sh")
    assert use.modes == {"install"}
    assert use.unresolved == []


def test_a_mode_in_a_list_handed_to_a_helper_that_unpacks_it_is_seen(put):
    path = put("setup", """
        SCRIPT = "x-word.sh"

        class Setup:
            def add(self, addr):
                return self._users(["add", addr], "added")

            def dropin(self):
                return self._users(["dropin"], "unit")

            def _users(self, args, how):
                argv = [self.path(SCRIPT), *args]

                def work():
                    return run(argv, how)
                return work
    """)
    use = _use(path, "x-word.sh")
    assert use.modes == {"add", "dropin"}
    assert use.unresolved == [], "список-параметр помощника — не «режим не узнать» у самого помощника"


def test_a_mode_given_as_a_helper_argument_is_seen(put):
    path = put("pair", """
        from typing import Literal

        SCRIPT = "x-dash.sh"
        Step = Literal["commit", "drop"]

        class Pair:
            def stage(self, link):
                return self._run(link, "--stage", {"PAIR_ID": "DUMMY"})

            def rekey(self, link, step: Step):
                if step == "commit":
                    pass
                return self._run(link, f"--rekey-{step}", {})

            def _run(self, link, mode, extra):
                return run(self.host, self.dir, SCRIPT, [mode], extra)
    """)
    use = _use(path, "x-dash.sh")
    assert use.modes == {"--stage", "--rekey-commit", "--rekey-drop"}, "f-строка шага — по перечню его аннотации"
    assert use.env == {"PAIR_ID"}
    assert use.unresolved == []


def test_a_string_in_another_place_of_the_helper_is_not_a_mode(put):
    path = put("pair", """
        SCRIPT = "x-dash.sh"

        class Pair:
            def stage(self):
                return self._run("--looks-like-a-mode", "--stage", {"K": "--also-not"}, label="--nor-this")

            def _run(self, link, mode, extra, *, label=""):
                return run(SCRIPT, [mode], extra, where=label)
    """)
    assert _use(path, "x-dash.sh").modes == {"--stage"}


def test_a_helper_that_does_not_run_the_script_gives_no_mode(put):
    path = put("pair", """
        SCRIPT = "x-dash.sh"

        class Pair:
            def stage(self):
                self._note("--quiet")
                return self._run("--stage")

            def _note(self, mode):
                log(mode, SCRIPT)

            def _run(self, mode):
                return run(SCRIPT, [mode])
    """)
    assert _use(path, "x-dash.sh").modes == {"--stage"}


def test_a_helper_of_an_imported_class_is_bound_by_its_definition(put):
    script = put("script", """
        SCRIPT = "x-dash.sh"

        class ZS:
            def done(self, mode, env):
                return self.host.run([self.dir + SCRIPT, mode], env=env)

            def ran(self, mode, env, timeout):
                return self.done(mode, env)

            def label(self, mode):
                return mode.removeprefix("--")
    """)
    ops = put("ops", """
        from PKG.script import ZS

        class Ops:
            def __init__(self, script: ZS):
                self._script = script

            def take(self):
                return self._script.ran("--take", {"GUEST_IF": "DUMMY"}, 5.0)

            def word(self):
                return self._script.label("--not-run")
    """)
    names = put("names", """
        from PKG.script import ZS

        def word(script: ZS):
            return script.label("--not-run")
    """)
    assert S.helper_scripts(ops, SCRIPTS, STYLES) == {"x-dash.sh"}
    use = _use(ops, "x-dash.sh")
    assert use.modes == {"--take"}, "режим проходит ran → done; метод, не зовущий скрипт, — не помощник"
    assert use.env == {"GUEST_IF"}
    assert S.helper_scripts(names, SCRIPTS, STYLES) == set()
    assert _use(script, "x-dash.sh", "x-dash.sh").modes == set(), "у помощника режима нет — он у вызывающего"
    assert _use(script, "x-dash.sh", "x-dash.sh").unresolved == []


def test_a_helper_argument_that_cannot_be_known_is_reported(put):
    path = put("slot", """
        SCRIPT = "x-dash.sh"

        class Slot:
            def put(self, step):
                mode = {"a": "--a"}.get(step)
                return self._run(mode)

            def _run(self, mode):
                return run(SCRIPT, [mode])
    """)
    use = _use(path, "x-dash.sh")
    assert use.modes == set()
    assert use.unresolved, "режим из данных молча не пропадает: строка — «не узнать»"
