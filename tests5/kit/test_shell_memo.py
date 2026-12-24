"""Память обвязки скриптов поставки (`tests5/kit/shell.py`) на процесс тестов: тексты, функции, глобальные, прогрев.

Цена ошибки: память, которая прячет правку, — тест, правящий свою копию склейки или файла, проверяет прежний текст и
зелёный на сломанном скрипте; прогрев подмены, забытый после пропажи файла, — подмены ведут в никуда, и прогоны
скриптов падают не по своей причине.
"""
from __future__ import annotations

import tempfile

from tests5.kit import shell


def test_a_function_is_taken_from_the_text_it_was_asked_from():
    text = "a() {\n  echo one\n}\nb() {\n  echo two\n}\n"
    edited = text.replace("echo one", "echo edited")
    assert shell.sh_func(text, "a") == "a() {\n  echo one\n}"
    assert shell.sh_func(edited, "a") == "a() {\n  echo edited\n}", "функция взята из прежнего текста, а не из копии"
    assert shell.sh_func(text, "a") == "a() {\n  echo one\n}", "копия подменила функцию исходного текста"
    assert shell.sh_func(text, "b") == "b() {\n  echo two\n}"


def test_a_global_and_the_flat_text_follow_an_edit_of_the_file(tmp_path, monkeypatch):
    """Подменённый путь скрипта и частей: правка файла посреди теста видна следующему вызову."""
    lib = tmp_path / "install" / "lib"
    lib.mkdir(parents=True)
    (lib / "part.sh").write_text("part() { :; }\n", encoding="utf-8")
    script = tmp_path / "awg-bot.sh"
    script.write_text('CORE_SERVICE="one"\n. "$SELF_DIR/install/lib/part.sh"\n', encoding="utf-8")
    monkeypatch.setattr(shell, "SCRIPT", script)
    monkeypatch.setattr(shell, "LIB_DIR", lib)
    assert shell.core_value("CORE_SERVICE") == "one"
    assert shell.flat() == 'CORE_SERVICE="one"\npart() { :; }\n'
    script.write_text('CORE_SERVICE="second"\n. "$SELF_DIR/install/lib/part.sh"\n', encoding="utf-8")
    (lib / "part.sh").write_text("part() { echo changed; }\n", encoding="utf-8")
    assert shell.core_value("CORE_SERVICE") == "second", "глобальная — из прежнего текста файла"
    assert shell.flat() == 'CORE_SERVICE="second"\npart() { echo changed; }\n', "склейка — из прежних файлов"


def test_the_runner_is_warmed_once_per_process_and_made_again_when_its_file_is_gone(tmp_path, monkeypatch):
    """Прогрев — запуск самого исполнителя: его тело здесь пишет строку в счётчик, так что запуски видны по факту."""
    import os
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(shell, "_RUNNER", [])
    home = tmp_path / f"awgbot-tests-{os.getuid()}"
    home.mkdir()
    runner, counter = home / "fake-run.sh", tmp_path / "warmed"
    runner.write_text(shell._FAKE_RUNNER_TEXT, encoding="utf-8")
    runner.chmod(0o755)
    (home / "fake-run.sh.body").write_text(f'echo run >> "{counter}"\n', encoding="utf-8")
    shell.fake_cmd(tmp_path / "bin-a", "exit 0\n")
    shell.fake_cmd(tmp_path / "bin-b", "exit 1\n")
    assert counter.read_text().count("run") == 1, "прогрев не один раз на процесс"
    runner.unlink()
    shell.fake_cmd(tmp_path / "bin-c", "exit 0\n")
    assert runner.is_file() and (tmp_path / "bin-c").resolve() == runner, "пропавший исполнитель не заведён заново"
