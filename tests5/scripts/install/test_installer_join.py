"""Установщик с командой подключения (`… | sudo bash -s -- --join AWGJ1.…`).

Разбор токена — на bash (base64url → od, поля по смещениям util/jointoken):
он обязан дать те же выпуск, слот и хост, что Python, иначе шлюз поставит
не тот выпуск. Качается ровно выпуск из токена, а не latest; битый токен —
отказ до сети; GitHub не ответил — отказ с отсылкой к пути без GitHub;
агент уже стоит — без меню: та же команда идёт (номер сопряжения от
`__join --going` равен номеру токена) — без вопроса, иначе вопрос; затем
`awg-bot.sh __join` (или обновление до выпуска токена и подключение следом).

Сеть подменена: curl — заглушка, пишущая, что у неё попросили.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import fake_cmd, put_core_env, tmp_env

ROOT = Path(__file__).resolve().parents[3]
INSTALLER = ROOT / "install" / "awg-bot-install.sh"


def _func(src: str, name: str) -> str:
    head = f"{name}() {{"
    assert head in src, f"нет функции {name}() — тест устарел"
    return head + src.split(head, 1)[1].split("\n}\n", 1)[0] + "\n}\n"


B2SUM = ('#!/bin/sh\n[ "$1" = "-l" ] || exit 2\nexec python3 -c \'import hashlib, sys; '
         'print(hashlib.blake2b(sys.stdin.buffer.read(), digest_size=int(sys.argv[1]) // 8).hexdigest(), "-")\' "$2"\n')


def _parse(token: str, *, b2sum: Path | None = None) -> subprocess.CompletedProcess:
    """join_parse под bash; b2sum — каталог с подставным b2sum (BLAKE2b с
    длиной дайджеста, как coreutils), иначе PATH без него."""
    src = INSTALLER.read_text(encoding="utf-8")
    prog = (_func(src, "join_sum_ok") + _func(src, "join_parse") + f'join_parse "{token}" && '
            'printf "%s|%s|%s|%s" "$JOIN_SLOT" "$JOIN_VER" "$JOIN_HOST" "$JOIN_ID"\n')
    path = f"{b2sum}:/usr/bin:/bin" if b2sum else "/usr/bin:/bin"
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20, env={"PATH": path})


@pytest.fixture()
def b2sum(tmp_path) -> Path:
    d = tmp_path / "b2"; d.mkdir()
    fake_cmd(d / "b2sum", B2SUM)
    return d


@pytest.mark.parametrize("token", ["AWGJ1.", "AWGJ2." + "A" * 60, "AWGJ1." + "A" * 60, "AWGJ1.!!!" + "A" * 60,
                                   "not a token"])
def test_the_shell_refuses_what_is_not_a_token(token):
    assert _parse(token).returncode != 0


def _existing(tmp_path, have: str, want: str, answer: str, role: str = "gateway", *, tty: bool = True,
              yes: bool = False, going: str = "", going_rc: int = 0, floor: str = "", tgz: Path | None = None,
              path: str = "/usr/bin:/bin"):
    """Фрагмент «агент уже стоит» с командой подключения: подставной
    awg-bot.sh пишет, чем его позвали; tty — есть ли терминал для вопроса
    (подменён дескриптором 3); going и going_rc — ответ `__join --going`
    (номер идущего сопряжения и код)."""
    src = INSTALLER.read_text(encoding="utf-8")
    start = 'if [[ -n "${JOIN_TOKEN:-}" && "$INSTALLED" -eq 1 ]]; then'
    assert start in src, "ветка «агент уже стоит» сменилась — тест устарел"
    frag = start + src.split(start, 1)[1].split("\nfi\n", 1)[0] + "\nfi\n"
    frag = frag.replace("< /dev/tty", "<&3")
    inst = tmp_path / "opt"; (inst / "venv" / "bin").mkdir(parents=True); (inst / "awgbot").mkdir()
    fake_cmd(inst / "venv" / "bin" / "python", "#!/bin/sh\n")
    (inst / "awgbot" / "__version__.py").write_text(f'__version__ = "{have}"\n', encoding="utf-8")
    log = tmp_path / "calls"
    fake_cmd(inst / "awg-bot.sh",
             f'#!/bin/sh\necho "awg-bot $* JOIN=${{AWG_UPDATE_THEN_JOIN-}} TOK=${{AWG_JOIN_TOKEN-}}" >> "{log}"\n'
             f'if [ "$1 $2" = "__join --going" ]; then printf "%s\\n" "{going}"; exit {going_rc}; fi\n')
    etc = tmp_path / "etc"; put_core_env(etc, role)
    src_root = tmp_path / "src"; src_root.mkdir()
    (src_root / "x").write_text("x", encoding="utf-8")
    if floor:                                       # линия совместимости поставки (COMPAT_FLOOR)
        (src_root / "awgbot" / "core").mkdir(parents=True)
        (src_root / "awgbot" / "core" / "compat.py").write_text(f'COMPAT_FLOOR = "{floor}"\n', encoding="utf-8")
    ans = tmp_path / "answers"; ans.write_text(answer + "\n", encoding="utf-8")
    # поставка распакована рядом или — архивом (кит шлюза), без распакованного дерева
    where = f'TGZ=""; SRC_ROOT="{src_root}"' if tgz is None else f'TGZ="{tgz}"; SRC_ROOT=""'
    prog = (
        "set -euo pipefail\n"
        f'INSTALL_DIR="{inst}"; ETC_DIR="{etc}"\n'
        "c_info=''; c_off=''\n"
        "log() { printf '[install] %s\\n' \"$*\"; }\n"
        "die() { printf '[install:ОШИБКА] %s\\n' \"$*\" >&2; exit 1; }\n"
        + "".join(_func(src, f) for f in ("installed_role", "ver_of", "ver_lt", "src_compat_floor",
                                          "compat_floor_why"))
        # свой каталог под архив установщик заводит прямо в /tmp — здесь в каталоге теста, чтобы не оставлять его
        + _func(src, "own_tmp_dir").replace("/tmp/awg-bot-own.", f"{tmp_path}/awg-bot-own.") +
        f'JOIN_TOKEN="AWGJ1.DUMMY"; export AWG_JOIN_TOKEN="$JOIN_TOKEN"; JOIN_VER="{want}"; {where}\n'
        f'JOIN_ID="{JOIN_ID}"; ASSUME_YES={int(yes)}; INSTALLED=1\n'     # рабочая установка 5.x: окружение и core.env
        + (f'exec 3<"{ans}"\n' if tty else "") + frag + "echo CONTINUE_INSTALL\n")
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env=tmp_env(tmp_path, path=path))     # архив для update — в каталоге теста
    return r, (log.read_text(encoding="utf-8").splitlines() if log.exists() else [])


JOIN_ID = "0123456789abcdef"
GOING = f"awg-bot __join --going JOIN= TOK=AWGJ1.DUMMY"
JOIN = "awg-bot __join JOIN= TOK=AWGJ1.DUMMY"


def _main(calls: list[str]) -> list[str]:
    """Вызовы сверх вопроса о номере идущего сопряжения."""
    return [c for c in calls if c != GOING]


def test_an_installed_agent_of_the_same_release_joins_without_a_menu(tmp_path):
    """Агент стоит, выпуск тот же — меню нет: вопрос и сразу `__join`
    (поставленное не ставится заново)."""
    r, calls = _existing(tmp_path, "3.4.0", "3.4.0", "y")
    assert r.returncode == 0, r.stderr
    assert "агент шлюза уже установлен (v3.4.0) — подключаю это устройство заново" in r.stderr
    assert "Что делаем?" not in r.stdout + r.stderr
    assert calls == [GOING, JOIN], calls


def test_an_installed_agent_of_another_release_is_updated_and_then_joins(tmp_path):
    r, calls = _existing(tmp_path, "3.3.1", "3.4.0", "y")
    assert r.returncode == 0, r.stderr
    assert calls[0] == GOING, "номер идущего сопряжения спрошен после обновления"
    main = _main(calls)
    assert len(main) == 1 and main[0].startswith("awg-bot __update ") and "JOIN=AWGJ1.DUMMY" in main[0], calls


def test_the_same_command_on_another_release_is_not_asked_and_still_updated_first(tmp_path):
    r, calls = _existing(tmp_path, "3.3.1", "3.4.0", "n", going=JOIN_ID)
    assert r.returncode == 0 and "Продолжить?" not in r.stdout + r.stderr, r.stderr
    assert calls[0] == GOING and _main(calls)[0].startswith("awg-bot __update "), calls


def test_an_installed_agent_below_the_line_of_the_release_is_refused_before_the_update(tmp_path):
    """Агент ниже линии совместимости выпуска токена (COMPAT_FLOOR поставки): этой
    поставкой он не обновляется — отказ одной строкой без подсказок с командами;
    update и join не зовутся."""
    r, calls = _existing(tmp_path, "3.4.1", "4.1.0", "y", floor="4.0.0")
    assert r.returncode != 0 and _main(calls) == [], (r.stderr, calls)
    assert "установлена v3.4.1, а поставка v4.1.0 обновляет установки не ниже v4.0.0" in r.stderr, r.stderr
    r, calls = _existing(tmp_path / "ok", "4.0.2", "4.1.0", "y", floor="4.0.0")
    main = _main(calls)
    assert r.returncode == 0 and len(main) == 1 and main[0].startswith("awg-bot __update "), (r.stderr, calls)


# tar с поведением GNU tar для `-xzOf АРХИВ --wildcards ШАБЛОН` (на стенде и
# на хостах — GNU; bsdtar --wildcards не знает): содержимое совпавших членов —
# в stdout, вызов — в журнал. Прочие режимы фрагменту не нужны — код 2.
GNU_TAR = ('#!/usr/bin/env python3\n'
           'import fnmatch, sys, tarfile\n'
           'open(sys.argv[0] + ".log", "a").write(" ".join(sys.argv[1:]) + "\\n")\n'
           'a = sys.argv[1:]\n'
           'if a[:1] != ["-xzOf"] or "--wildcards" not in a: sys.exit(2)\n'
           'pats = a[a.index("--wildcards") + 1:]\n'
           'with tarfile.open(a[1], "r:gz") as t:\n'
           '    for m in t.getmembers():\n'
           '        if m.isfile() and any(fnmatch.fnmatch(m.name, p) for p in pats):\n'
           '            sys.stdout.buffer.write(t.extractfile(m).read())\n')


def _kit(tmp_path: Path, floor: str) -> Path:
    """Архив поставки, как его собирает `tar czf … -C поставка .` (члены «./…»)."""
    import io
    import tarfile
    tgz = tmp_path / "kit" / "awg-bot.tgz"; tgz.parent.mkdir(parents=True)
    files = {"./awgbot/__version__.py": b'__version__ = "4.1.0"\n'}
    if floor:
        files["./awgbot/core/compat.py"] = f'COMPAT_FLOOR = "{floor}"\n'.encode()
    with tarfile.open(tgz, "w:gz") as t:
        for name, raw in files.items():
            ti = tarfile.TarInfo(name); ti.size = len(raw); t.addfile(ti, io.BytesIO(raw))
    return tgz


def _gnu_tar(tmp_path: Path) -> tuple[str, Path]:
    d = tmp_path / "gnubin"; d.mkdir(parents=True)
    (d / "tar").write_text(GNU_TAR, encoding="utf-8")       # исполняемый Python сам, не телом sh (как у fake_cmd)
    (d / "tar").chmod(0o755)
    return f"{d}:/usr/bin:/bin", d / "tar.log"


@pytest.mark.parametrize("have, refused", [("3.4.1", True), ("4.0.2", False)], ids=["below", "at-or-above"])
def test_with_an_archive_the_join_path_reads_the_line_from_inside_the_archive(tmp_path, have, refused):
    """Кит шлюза — архив без распакованного дерева: линия совместимости берётся
    из compat.py внутри архива. Не прочти её — агент ниже линии поехал бы на
    поставку, которая его не обновляет."""
    path, tar_log = _gnu_tar(tmp_path)
    tgz = _kit(tmp_path, "4.0.0")
    r, calls = _existing(tmp_path, have, "4.1.0", "y", tgz=tgz, path=path)
    reads = tar_log.read_text(encoding="utf-8").splitlines() if tar_log.exists() else []
    assert any(ln.startswith(f"-xzOf {tgz} ") and "compat.py" in ln for ln in reads), \
        f"линия не читалась из архива: {reads}"
    calls = _main(calls)
    if refused:
        assert r.returncode != 0 and calls == [], (r.stderr, calls)
        assert "установлена v3.4.1, а поставка v4.1.0 обновляет установки не ниже v4.0.0" in r.stderr, r.stderr
    else:
        assert r.returncode == 0, r.stderr
        assert len(calls) == 1 and calls[0].startswith(f"awg-bot __update {tgz} "), calls


def test_an_archive_without_the_line_is_not_refused_on_the_join_path(tmp_path):
    """Линии в архиве нет (compat.py без COMPAT_FLOOR или его нет вовсе) —
    сравнивать не с чем: обновление и подключение, как раньше."""
    path, tar_log = _gnu_tar(tmp_path)
    tgz = _kit(tmp_path, "")
    r, calls = _existing(tmp_path, "3.4.1", "4.1.0", "y", tgz=tgz, path=path)
    calls = _main(calls)
    assert r.returncode == 0 and len(calls) == 1 and calls[0].startswith(f"awg-bot __update {tgz} "), (r.stderr, calls)


def test_no_means_nothing_changes(tmp_path):
    r, calls = _existing(tmp_path, "3.4.0", "3.4.0", "n")
    assert r.returncode == 0 and calls == [GOING] and "отмена — ничего не изменено" in r.stdout
    assert "CONTINUE_INSTALL" not in r.stdout


def test_a_server_is_not_turned_into_a_gateway(tmp_path):
    """Команду для шлюза запустили на сервере AWG — отказ, ничего не тронуто."""
    r, calls = _existing(tmp_path, "3.4.0", "3.4.0", "y", role="server")
    assert r.returncode != 0 and calls == []
    assert "здесь установлен сервер AWG, а команда подключения — для шлюза" in r.stderr


def test_the_same_command_still_running_is_not_asked_again(tmp_path):
    """Та же команда ещё идёт (номер от `__join --going` равен номеру токена) — без вопроса, сразу
    `__join` (покажет код и ход), и без терминала тоже."""
    for tty in (True, False):
        here = tmp_path / f"tty{int(tty)}"; here.mkdir()
        r, calls = _existing(here, "3.4.0", "3.4.0", "n", going=JOIN_ID, tty=tty)
        assert r.returncode == 0, r.stderr
        assert "уже идёт — показываю ход" in r.stdout and "Продолжить?" not in r.stdout + r.stderr
        assert calls == [GOING, JOIN], calls


@pytest.mark.parametrize("going, going_rc", [("ffffffffffffffff", 0), ("", 0), ("", 3), ("", 1)],
                         ids=["other", "none", "agent-silent", "refused"])
def test_another_none_or_no_answer_about_the_running_command_is_asked(tmp_path, going, going_rc):
    r, calls = _existing(tmp_path, "3.4.0", "3.4.0", "n", going=going, going_rc=going_rc)
    assert r.returncode == 0 and calls == [GOING] and "отмена — ничего не изменено" in r.stdout, (r.stderr, calls)


@pytest.mark.parametrize("have", ["3.4.0", "3.3.1"])
@pytest.mark.parametrize("tty", [True, False])
def test_a_gateway_never_connected_is_not_asked_about_former_keys(tmp_path, have, tty):
    """Подключение отменили до кода и выполнили новую команду: прежних ключей нет, вопрос о них лишний."""
    r, calls = _existing(tmp_path, have, "3.4.0", "n", going="new", tty=tty)
    assert r.returncode == 0 and "Продолжить?" not in r.stdout + r.stderr, r.stderr
    assert "ещё не подключён — подключаю" in r.stdout and calls[0] == GOING and len(calls) == 2, calls


def test_without_a_terminal_it_asks_for_yes(tmp_path):
    """Трубой кита терминала нет — не молчаливое «нет» и не падение
    read, а внятный отказ; с --yes — подключение без вопроса."""
    r, calls = _existing(tmp_path, "3.4.0", "3.4.0", "y", tty=False)
    assert r.returncode != 0 and calls == [GOING]
    assert "нет терминала" in r.stderr and "--yes" in r.stderr, r.stderr
    (tmp_path / "y").mkdir()
    r, calls = _existing(tmp_path / "y", "3.4.0", "3.4.0", "", tty=False, yes=True)
    assert r.returncode == 0 and calls == [GOING, JOIN], (r.stderr, calls)


def test_the_installer_reads_no_file_of_the_pairing():
    """Сопряжение — запись в базе агента: установщик спрашивает агента, а не файл на диске."""
    src = INSTALLER.read_text(encoding="utf-8")
    assert "join.json" not in src and "JOIN_STATE_FILE" not in src
