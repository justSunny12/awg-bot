"""awg-bot.sh: подмена кода первой половиной обновления — по плану возврата (вид update журнала
prev-return, install/lib/update.sh и prevreturn.sh).

План с исполнителем этой версии рядом ложится до останова частей и снимается, только когда новый код и
отметка второй половины уже на диске; `awg-bot.sh` с места не уходит — новый ложится поверх одним
переименованием после сброса на диск. Оборванная в любой точке подмена (питание, kill -9) кончается
прежней версией при запуске службы хоста — без единой команды человека; отказ и сигнал — той же дорогой
в ловушке первой половины. Вид update трогает только код: окружение, удержание набора, снимок, сторож —
как были.

Цена ошибки: обрыв посреди переноса или копирования оставлял по пути юнита пустой, половинный или
отсутствующий скрипт и дерево из частей двух версий — служба хоста в петле перезапусков навсегда, прежний
код цел в .prev-code, а доводить нечем. Хост — настоящее обновление целиком (стенд test_review_fixes_update_run),
обе версии — настоящий скрипт с частями install/lib; обрыв — `kill -9` установщика на входе функции или
подставными mv и cp посреди переноса и копирования.
"""
from __future__ import annotations

import fcntl
import hashlib
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from awgbot.render.updates import LOST
from tests5.kit.shell import LIB_DIR, unflat
from tests5.scripts.update.test_review_fixes_update_run import _Box, _exe

pytestmark = pytest.mark.unit

HOLD = "a1b2c3d4"
NEW_SCRIPT = ".awg-bot.sh.new"

# Перенос первой половины (`mv -t`): CUT_MV — имена, которые уходят до обрыва; CUT_MV_FAIL=N — отказ после
# N записей. CUT_RENAME — обрыв перед переименованием нового скрипта на место; CUT_MV_BACK — имя, которое
# возврат переноса назад не переименует (и из .prev-code на место); CUT_MV_DROP — имя, которое возврат не
# уберёт с места в .drop-code
_MV = r'''#!/bin/sh
if [ "$1" = "-t" ]; then
  d="$2"; shift 2
  if [ -n "$CUT_MV" ]; then
    for n in $CUT_MV; do for f in "$@"; do [ "${f##*/}" = "$n" ] && /bin/mv "$f" "$d"; done; done
    kill -9 "$AWG_TEST_PID"; exit 1
  fi
  if [ -n "$CUT_MV_FAIL" ]; then
    i=0; for f in "$@"; do [ "$i" -ge "$CUT_MV_FAIL" ] && exit 1; /bin/mv "$f" "$d"; i=$((i+1)); done; exit 1
  fi
  exec /bin/mv "$@" "$d"
fi
if [ -n "$CUT_MV_BACK" ] && [ "$1" = "-f" ]; then
  case "$2" in */.prev-code/"$CUT_MV_BACK") exit 1 ;; esac
fi
if [ -n "$CUT_MV_DROP" ] && [ "$1" = "-f" ]; then
  case "$3" in */.drop-code/) [ "${2##*/}" = "$CUT_MV_DROP" ] && exit 1 ;; esac
fi
if [ -n "$CUT_RENAME" ]; then
  case "$*" in *"/.awg-bot.sh.new "*) kill -9 "$AWG_TEST_PID"; exit 1 ;; esac
fi
exec /bin/mv "$@"
'''

# Копии первой половины: CUT_CP=half-script — копия прежнего скрипта в .prev-code половиной; before — до
# копирования нового; mid — новое легло без скрипта и с файлом-половиной; half-new — новый скрипт под
# временным именем половиной. CUT_HOW: kill (по умолчанию) | fail (отказ cp) | sig (сигнал CUT_SIG только
# установщику, копия доходит до конца — только с before) | group (файл-признак CUT_FLAG и долгий сон: сигнал
# группе шлёт тест)
_CP = r'''#!/bin/sh
half() { n=$(( $(wc -c < "$1") / 2 )); head -c "$n" "$1" > "$1.h"; /bin/mv "$1.h" "$1"; }
cut() {
  case "$CUT_HOW" in
    fail) exit 1 ;;
    sig) kill -"$CUT_SIG" "$AWG_TEST_PID"; return 0 ;;
    group) : > "$CUT_FLAG"; /bin/sleep 30; exit 1 ;;
  esac
  kill -9 "$AWG_TEST_PID"; exit 1
}
if [ "$1" = "-p" ] && [ "$CUT_CP" = half-script ]; then
  case "$3" in */.prev-code/) n=$(( $(wc -c < "$2") / 2 )); head -c "$n" "$2" > "$3awg-bot.sh"; cut ;; esac
fi
if [ "$1" = "-a" ] && [ -n "$CUT_CP" ]; then
  case "$CUT_CP" in
    before) cut ;;
    mid) /bin/cp -a "$2" "$3"; /bin/rm -f "$3/.awg-bot.sh.new"; half "$3/whose"
         # скрипт в распакованном под своим именем — его запись на месте оборвана посреди
         if [ -e "$2/awg-bot.sh" ]; then half "$3/awg-bot.sh"; fi
         cut ;;
    half-new) /bin/cp -a "$2" "$3"; half "$3/.awg-bot.sh.new"; cut ;;
  esac
fi
exec /bin/cp "$@"
'''

# распакованное во временном каталоге не убирается (CUT_RM)
_RM = r'''#!/bin/sh
if [ -n "$CUT_RM" ] && [ "$1" = "-rf" ]; then case "$2" in "$TMPDIR"/tmp.*) exit 1 ;; esac; fi
exec /bin/rm "$@"
'''

# сброс на диск — в журнал вызовов: что лежит в момент сброса (новый скрипт под временным именем, отметка
# второй половины, временный файл сторожа). У BSD sync аргументов нет — подставной их принимает всегда
_SYNC = r'''#!/bin/sh
s() { if [ -e "$1" ]; then echo 1; else echo 0; fi; }
echo "sync $* new=$(s "$INST/.awg-bot.sh.new") post=$(s "$POST") guard=$(s "$GUARD")" >> "$CALLS"
exit 0
'''


def _signals_default() -> None:
    """Потомку — сигналы по умолчанию: под xdist на Linux INT у работника отведён, а отведённый на входе
    сигнал bash ни перехватить, ни вернуть не может."""
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.SIG_DFL)


class _Plan(_Box):
    """Стенд полного обновления: обе версии — настоящий скрипт с частями install/lib (исполнитель плана
    копирует их, блок передачи отдаёт ему исполнение), подставные mv, cp, rm и sync точек обрыва."""

    def __init__(self, tmp: Path):
        super().__init__(tmp)
        self.root = tmp / "var" / "lib" / "awg-core"
        for name, body in (("mv", _MV), ("cp", _CP), ("rm", _RM), ("sync", _SYNC)):
            _exe(self.bin / name, body)
        with (tmp / "hook.sh").open("a", encoding="utf-8") as f:
            f.write("export AWG_TEST_PID=$$\n")

    def _files(self, version: str, tag: str) -> dict[str, tuple[bytes, int]]:
        files = super()._files(version, tag)
        files["awg-bot.sh"] = (self.code(tag), 0o755)
        if tag != "old":
            files[f"fresh-{tag}/only"] = (tag.encode(), 0o644)      # запись верхнего уровня, которой у прежней нет
        return files

    def code(self, tag: str) -> bytes:
        return f"{unflat(self.script)}# {tag}\n".encode()

    def _env(self, hold: str, keep: bool, env: dict | None) -> dict:
        full = {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "CALLS": str(self.calls),
                "HOME": str(self.tmp), "TMPDIR": str(self.tmp / "t"), "INST": str(self.inst),
                "POST": str(self.root / "update-post"), "GUARD": str(self.root / "update-guard.part")}
        if hold:
            full["AWG_UPDATE_HOLD"] = hold
        if keep:
            full["AWG_UPDATE_KEEP"] = "1"
        full.update(env or {})
        return full

    def run(self, *args: str, hold: str = "", keep: bool = True, env: dict | None = None,
            **kw) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(self.inst / "awg-bot.sh"), *args], capture_output=True, text=True,
                              timeout=60, env=self._env(hold, keep, env), preexec_fn=_signals_default, **kw)

    def popen(self, *args: str, env: dict | None = None) -> subprocess.Popen:
        """Установщик своей сессией (как из терминала): сигнал группе — как Ctrl-C."""
        return subprocess.Popen(["bash", str(self.inst / "awg-bot.sh"), *args], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=self._env("", True, env),
                                preexec_fn=_signals_default, start_new_session=True)

    def hook(self, text: str) -> None:
        with (self.tmp / "hook.sh").open("a", encoding="utf-8") as f:
            f.write(text + "\n")

    def cut(self, version: str, tag: str, *, at: str = "", env: dict | None = None) -> subprocess.CompletedProcess:
        """Обновление, убитое в точке: `at` — функция, на входе которой kill -9, или подставные (env)."""
        path = self.tmp / "hook.sh"
        was = path.read_text(encoding="utf-8")
        if at:
            self.hook(f"{at}() {{ kill -9 $$; }}")
        self.calls.write_text("", encoding="utf-8")
        try:
            r = self.run("update", str(self.tgz(version, tag)), env=env)
        finally:
            path.write_text(was, encoding="utf-8")
        assert r.returncode == -9, r.stdout + r.stderr
        return r

    def start(self) -> subprocess.CompletedProcess:
        """Запуск службы хоста (ExecStartPre юнита: путь установки) — и ничего больше."""
        self.calls.write_text("", encoding="utf-8")
        r = self.run("__update_guard", "--start")
        assert r.returncode == 0, r.stdout + r.stderr
        return r

    def journal(self) -> Path:
        return self.root / "prev-return"

    def engine(self) -> Path:
        return self.root / "prev-return.run"


def _stops(log: list[str]) -> list[str]:
    """Остановки частей и службы хоста (таймер сторожа — не часть)."""
    return [c for c in log if c.split()[:2] == ["systemctl", "stop"] and not c.endswith(".timer")]


def _tree(root: Path, skip: tuple[str, ...] = ()) -> dict[str, tuple]:
    """Каталог установки пофайлово: состав, sha256 и режим; окружения и `skip` — мимо."""
    out: dict[str, tuple] = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if rel.parts[0] in (".venvs", "venv", *skip):
            continue
        if p.is_symlink():
            out[str(rel)] = ("link", os.readlink(p))
        elif p.is_file():
            out[str(rel)] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mode & 0o7777)
        else:
            out[str(rel)] = ("dir", p.stat().st_mode & 0o7777)
    return out


def _stacked(tmp_path: Path) -> tuple[_Plan, dict]:
    """Стоит v3.4.2 («third») — вторая ступень хода набора, ещё не вышедшая на связь: удержание набора
    (v3.4.0, окружение A), сторож на v3.4.1 («mid»), её код в .prev-code, её окружение — в .venvs/.prev.
    Ответ — то, что первая половина следующего обновления оставляет и что вернуть должна."""
    box = _Plan(tmp_path)
    box.update("3.4.1", "mid", hold=HOLD)
    box.alive("3.4.1")
    box.update("3.4.2", "third", hold=HOLD)
    assert (box.inst / ".venvs" / ".prev").exists() and (box.inst / ".hold-code").is_dir()
    before = {"tree": _tree(box.inst, (".prev-code",)), "venv": os.readlink(box.inst / "venv"),
              "envs": sorted(os.listdir(box.inst / ".venvs")),
              "hold": (box.root / "update-hold").read_bytes()}
    return box, before


def _back(box: _Plan, before: dict) -> None:
    """Прежняя версия целиком: код пофайлово, окружение и удержание набора — те же; ни плана, ни исполнителя,
    ни отметок; агент и бот подняты, не дожидаясь."""
    assert _tree(box.inst, (".prev-code",)) == before["tree"]
    for name in (".prev-code", ".drop-code", NEW_SCRIPT):
        assert not (box.inst / name).exists(), name
    assert os.readlink(box.inst / "venv") == before["venv"]
    envs = sorted(os.listdir(box.inst / ".venvs"))
    assert [e for e in envs if e != ".prev"] == [e for e in before["envs"] if e != ".prev"]
    assert (box.root / "update-hold").read_bytes() == before["hold"]
    for name in ("prev-return", "prev-return.run", "update-post", "update-running", "update-guard"):
        assert not (box.root / name).exists(), name
    for name in ("update-rolled-back", "update-aborted"):
        assert not (box.data / name).exists(), name
    log = box.log()
    assert "systemctl start --no-block awg-agent" in log and "systemctl start --no-block awg-bot" in log, log


# ── точки окна: что по пути юнита и чем кончается запуск службы хоста ────────

_POINTS = {
    "plan-laid": {"at": "parts_stop"},
    "moving-awgbot-gone": {"env": {"CUT_MV": "awgbot"}},
    "moving-install-gone": {"env": {"CUT_MV": "awgbot install whose"}},
    "script-copy-half": {"env": {"CUT_CP": "half-script"}},
    "moved": {"env": {"CUT_CP": "before"}},
    "copying": {"env": {"CUT_CP": "mid"}},
    "new-script-half": {"env": {"CUT_CP": "half-new"}},
    "before-rename": {"env": {"CUT_RENAME": "1"}},
    "renamed": {"at": "update_post_mark"},
    "post-mark-plan-left": {"at": "prev_return_gone"},
}


@pytest.mark.parametrize("point", list(_POINTS))
def test_a_cut_anywhere_in_the_swap_ends_in_the_old_version_at_service_start(tmp_path, point):
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", **_POINTS[point])
    # по пути юнита — целый скрипт одной из двух версий
    assert (box.inst / "awg-bot.sh").read_bytes() in (box.code("third"), box.code("fourth"))
    assert box.journal().is_file() and (box.engine() / "awg-bot.sh").read_bytes() == box.code("third")
    if point in ("renamed", "post-mark-plan-left"):
        assert (box.inst / "awg-bot.sh").read_bytes() == box.code("fourth")
        # исполняет копия прежней версии: части на месте — новой, и отравлены
        with (box.inst / "install" / "lib" / "prevreturn.sh").open("a", encoding="utf-8") as f:
            f.write("prev_return_run() { exit 98; }\n")
    r = box.start()
    assert "обновление до v3.4.3 прервано — возвращаю v3.4.2" in r.stderr, r.stderr
    assert LOST[1:] not in r.stderr, "новая версия не работала — терять нечего"
    _back(box, before)


def test_the_plan_is_dropped_only_after_the_mark_of_the_second_half(tmp_path):
    """Убит на входе во вторую половину: план снят, отметка второй половины — новой и прежней версий;
    запуск службы хоста возвращает прежнюю по ней (журнал вида post)."""
    box, before = _stacked(tmp_path)
    box.hook('if [ "${1:-}" = "__post_update" ] && [ -n "${CUT_POST:-}" ]; then kill -9 $$; fi')
    box.cut("3.4.3", "fourth", env={"CUT_POST": "1"})
    assert not box.journal().exists() and not box.engine().exists()
    post = dict(ln.split("=", 1) for ln in (box.root / "update-post").read_text(encoding="utf-8").splitlines())
    assert post["VERSION"] == "3.4.3" and post["PREV"] == "3.4.2"
    r = box.start()
    assert "вторая половина обновления до v3.4.3 прервана — возвращаю v3.4.2" in r.stderr, r.stderr
    assert LOST[1:] in r.stderr, "о возможной потере изменений не сказано"
    _back(box, before)


def test_both_marks_are_left_when_the_plan_is_cut_before_its_drop(tmp_path):
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", at="prev_return_gone")
    assert box.journal().is_file() and (box.root / "update-post").is_file()


def test_the_plan_lies_before_the_parts_stop_and_names_only_the_code(tmp_path):
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", at="parts_stop")
    head = box.journal().read_text(encoding="utf-8").splitlines()
    assert head == ["WHO=update", "VERSION=3.4.3", "PREV=3.4.2", f"CODE={box.inst}/.prev-code", "ENV=", "DATA=0", "HOW="]
    assert not _stops(box.log()), "части остановлены до плана"
    assert not list((box.inst / ".prev-code").iterdir())
    box.start()
    _back(box, before)


# ── план не лёг — подмены нет ───────────────────────────────────────────────

@pytest.mark.parametrize("how", ["head", "engine"])
def test_without_the_plan_nothing_is_stopped_or_moved(tmp_path, how):
    box, before = _stacked(tmp_path)
    if how == "head":
        (box.root / "prev-return.part").mkdir()
    else:
        box.hook("engine_copy() { return 1; }")
    box.calls.write_text("", encoding="utf-8")
    r = box.run("update", str(box.tgz("3.4.3", "fourth")))
    assert r.returncode != 0 and "план возврата не записан" in r.stderr and "код НЕ подменён" in r.stderr, r.stderr
    assert not _stops(box.log())
    assert (box.data / "update-first-failed").exists()
    assert not box.journal().exists() and not box.engine().exists() and not (box.inst / ".prev-code").exists()
    assert _tree(box.inst, (".prev-code",)) == before["tree"]


@pytest.mark.parametrize("how", ["version", "residue", "no-script"])
def test_what_the_plan_needs_is_checked_before_the_stop(tmp_path, how):
    box, before = _stacked(tmp_path)
    tgz = box.tgz("3.4.3", "fourth")
    if how == "version":
        (box.inst / "awgbot" / "__version__.py").write_text("# нет версии\n", encoding="utf-8")
        words = "версия установленного кода не прочитана"
    elif how == "residue":
        stuck = box.inst / ".prev-code" / "stuck"; stuck.mkdir(); (stuck / "f").write_text("x", encoding="utf-8")
        stuck.chmod(0o500)
        words = "не очищается"
    else:
        import io
        import tarfile
        buf = io.BytesIO()
        with tarfile.open(tgz) as src, tarfile.open(fileobj=buf, mode="w:gz") as dst:
            for m in src.getmembers():
                if m.name != "awg-bot/awg-bot.sh":
                    dst.addfile(m, src.extractfile(m) if m.isfile() else None)
        tgz.write_bytes(buf.getvalue())
        words = "в архиве нет awg-bot.sh"
    box.calls.write_text("", encoding="utf-8")
    try:
        r = box.run("update", str(tgz))
    finally:
        if how == "residue":
            stuck.chmod(0o700)
    assert r.returncode != 0 and words in r.stderr and "код НЕ подменён" in r.stderr, r.stderr
    assert not _stops(box.log())
    assert not box.journal().exists()


def _reshaped(tgz: Path, *, earlier: bool) -> Path:
    """Тот же архив без перечня библиотек; earlier — и код поставки прежнего вида, который перечня не знает."""
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(tgz) as src, tarfile.open(fileobj=buf, mode="w:gz") as dst:
        for m in src.getmembers():
            if m.name == "awg-bot/requirements.lock":
                continue
            raw = src.extractfile(m).read() if m.isfile() else None
            if raw is not None and earlier and m.name.endswith(".sh"):
                raw = raw.replace(b"requirements.lock", b"requirements.txt"); m.size = len(raw)
            dst.addfile(m, io.BytesIO(raw) if raw is not None else None)
    tgz.write_bytes(buf.getvalue())
    return tgz


def test_an_archive_without_the_list_its_code_needs_is_refused_before_the_stop(tmp_path):
    box, before = _stacked(tmp_path)
    box.calls.write_text("", encoding="utf-8")
    r = box.run("update", str(_reshaped(box.tgz("3.4.3", "fourth"), earlier=False)))
    assert r.returncode != 0 and "в архиве нет перечня библиотек" in r.stderr and "код НЕ подменён" in r.stderr, r.stderr
    assert not _stops(box.log())
    assert not box.journal().exists() and _tree(box.inst, (".prev-code",)) == before["tree"]


def test_an_archive_of_the_earlier_kind_goes_without_the_list(tmp_path):
    """Поставка до перечня ставит библиотеки своим кодом по requirements.txt, и встретить её законно: шлюз
    ведёт назад набором сервер, вернувшийся откатом по снимку. Первая половина её не отвергает."""
    box, _ = _stacked(tmp_path)
    r = box.run("update", str(_reshaped(box.tgz("3.4.3", "fourth"), earlier=True)))
    assert r.returncode == 0, r.stdout + r.stderr
    assert (box.inst / "whose").read_text(encoding="utf-8") == "fourth"


@pytest.mark.parametrize("line, value", [("DATA", "1"), ("ENV", "{inst}/.venvs/A"), ("CODE", "{inst}/.hold-code")])
def test_a_plan_of_another_form_is_dropped_untouched(tmp_path, line, value):
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", at="parts_stop")
    shutil.rmtree(box.engine())                       # журнал без исполнителя — его читает код на месте
    text = box.journal().read_text(encoding="utf-8")
    old = next(ln for ln in text.splitlines() if ln.startswith(f"{line}="))
    box.journal().write_text(text.replace(old, f"{line}={value.format(inst=box.inst)}"), encoding="utf-8")
    r = box.start()
    assert "журнал возврата не этой установки или не по форме — убран, ничего не менялось" in r.stderr, r.stderr
    assert not box.journal().exists() and _tree(box.inst, (".prev-code",)) == before["tree"]


def test_the_return_by_the_plan_leaves_the_environment_record_alone(tmp_path):
    """Запись о прежнем окружении под планом обновления не трогается: она — прошлого обновления
    (удержание набора, снимок), а откат по ней увёл бы окружение на версию раньше прежней."""
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "before"})
    other = box.inst / ".venvs" / "A"
    (box.inst / ".venvs" / ".prev").write_text(f"{other}\n", encoding="utf-8")
    box.start()
    assert os.readlink(box.inst / "venv") == before["venv"]
    assert (box.inst / ".venvs" / ".prev").read_text(encoding="utf-8") == f"{other}\n"


def test_the_first_half_drops_the_environment_record_of_the_dropped_old_code(tmp_path):
    """Обновление поверх неподтверждённого: прежний код прошлого обновления уходит — и запись о его
    окружении с ним; иначе возврат второй половины до смены окружения увёл бы ссылку venv на него."""
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", at="parts_stop")
    assert not (box.inst / ".venvs" / ".prev").exists()


# ── ловушка первой половины — тем же исполнителем ───────────────────────────

@pytest.mark.parametrize("how", ["stop-fails", "copy-fails", "move-fails", "no-moved-line", "post-mark-fails"])
def test_the_trap_of_the_first_half_returns_by_the_plan(tmp_path, how):
    box, before = _stacked(tmp_path)
    env: dict = {}
    if how == "stop-fails":                          # план лежит, части уже стоят, а перенос не начат
        box.hook("parts_down() { exit 3; }")
    elif how == "copy-fails":
        env = {"CUT_CP": "mid", "CUT_HOW": "fail"}
    elif how == "move-fails":
        env = {"CUT_MV_FAIL": "2"}
    elif how == "no-moved-line":
        box.hook('prev_return_step() { [[ "${PR_ON:-0}" == "1" ]] || return 0; [[ "$*" != "step moved" ]] || return 1; '
                 'printf "%s\\n" "$*" >> "$PREV_RETURN"; }')
    else:
        box.hook("update_post_mark() { return 1; }")
    box.calls.write_text("", encoding="utf-8")
    r = box.run("update", str(box.tgz("3.4.3", "fourth")), env=env)
    assert r.returncode not in (0, -9), r.stdout + r.stderr
    assert "обновление прервалось" in r.stderr, r.stderr
    log = box.log()
    assert "systemctl start awg-agent" in log and "systemctl start awg-bot" in log, log
    assert not box.journal().exists() and not box.engine().exists()
    assert _tree(box.inst, (".prev-code",)) == before["tree"]
    assert not (box.inst / ".prev-code").exists() and not (box.inst / ".drop-code").exists()
    assert os.readlink(box.inst / "venv") == before["venv"]


# ── прежний код не встал: план остаётся, над смесью не запускается ничего ───

# отказ шага «прежнее на место»: без строки step moved — возврат переноса назад, с ней — restore_prev_code
_STUCK = {"not-moved": ({}, "prev_return_step() { [[ \"${PR_ON:-0}\" == \"1\" ]] || return 0; "
                             "[[ \"$*\" != \"step moved\" ]] || return 1; printf \"%s\\n\" \"$*\" >> \"$PREV_RETURN\"; }"),
          "moved": ({"CUT_CP": "mid", "CUT_HOW": "fail"}, "")}


def _left(box: _Plan, r: subprocess.CompletedProcess, starts: bool = False) -> None:
    """План и исполнитель лежат, отметки смеси нет, остаток прежнего — в .prev-code, строка его называет;
    ни одного запуска."""
    assert box.journal().is_file() and (box.engine() / "awg-bot.sh").read_bytes() == box.code("third")
    assert (box.root / "parts-paused").is_file(), "признак остановленных частей не лёг — ручной запуск их не поднимет"
    assert (box.inst / ".prev-code" / "install" / "awg.lock").is_file(), "остаток прежнего кода убран"
    assert [ln for ln in r.stderr.splitlines() if str(box.inst / ".prev-code") in ln and "install" in ln], r.stderr
    assert not [c for c in box.log() if c.split()[:2] == ["systemctl", "start"]], box.log()


@pytest.mark.parametrize("how", list(_STUCK))
def test_a_trap_that_does_not_bring_the_old_code_back_leaves_the_plan(tmp_path, how):
    box, _ = _stacked(tmp_path)
    env, hook = _STUCK[how]
    if hook:
        box.hook(hook)
    box.calls.write_text("", encoding="utf-8")
    r = box.run("update", str(box.tgz("3.4.3", "fourth")), env={**env, "CUT_MV_BACK": "install"})
    assert r.returncode not in (0, -9), r.stdout + r.stderr
    assert ("step moved" in box.journal().read_text(encoding="utf-8").splitlines()) is (how == "moved")
    _left(box, r)


def test_a_plan_removed_by_hand_gets_the_parts_up_at_the_next_service_start(tmp_path):
    """Ловушка из терминала оставила план (части остановил parts_stop, а не запуск службы хоста), человек
    убрал план руками: запуск службы хоста поднимает агента и бота по признаку parts-paused."""
    box, _ = _stacked(tmp_path)
    env, hook = _STUCK["not-moved"]
    box.hook(hook)
    box.calls.write_text("", encoding="utf-8")
    box.run("update", str(box.tgz("3.4.3", "fourth")), env={**env, "CUT_MV_BACK": "install"})
    shutil.move(box.inst / ".prev-code" / "install", box.inst / "install")     # человек вернул остаток сам
    box.journal().unlink()
    box.start()
    log = box.log()
    assert "systemctl start --no-block awg-agent" in log and "systemctl start --no-block awg-bot" in log, log
    assert not (box.root / "parts-paused").exists()


# Части при запуске службы хоста: boot — стартовые задания агента и бота ждут службу хоста (inactive), признака
# parts-paused нет, parts_pause их не трогает; paused — то же, но признак лежит; running — части работают
_PARTS_AT_START = {
    "boot": ("3", "inactive", False),
    "paused": ("3", "inactive", True),
    "running": ("", "", None),
}


@pytest.mark.parametrize("parts", list(_PARTS_AT_START))
@pytest.mark.parametrize("point", ["moving-install-gone", "copying"])
def test_a_service_start_that_does_not_bring_the_old_code_back_stops_itself_and_the_parts(tmp_path, point, parts):
    """Запуск службы хоста: прежний код не встал — план цел, запуск останавливает бота, затем агента (с
    ожиданием), последним ставит останов себя заданием и ждёт, пока юнит в activating; причина снята —
    следующий запуск возвращает прежнюю версию целиком и поднимает части. При загрузке (частей не трогал
    parts_pause) остановов ровно три: останов своего юнита первым убил бы того, кто ставит остальные."""
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", **_POINTS[point])
    rc, state, paused = _PARTS_AT_START[parts]
    if paused is not None:
        (box.root / "parts-paused").unlink(missing_ok=True)
        if paused:
            (box.root / "parts-paused").write_text("", encoding="utf-8")
    box.calls.write_text("", encoding="utf-8")
    # юнит в activating, пока задание останова его не снимет: первый опрос — activating, второй — уже нет
    real = box.bin / "systemctl.real"
    (box.bin / "systemctl").rename(real)
    parts_case = (f'case "$*" in "is-active --quiet awg-agent"|"is-active --quiet awg-bot") '
                  f'echo "systemctl $*" >> "$CALLS"; exit {rc} ;;\n'
                  f'"show -p ActiveState --value awg-agent"|"show -p ActiveState --value awg-bot") '
                  f'echo "systemctl $*" >> "$CALLS"; echo {state}; exit 0 ;; esac\n') if rc else ""
    _exe(box.bin / "systemctl", '#!/bin/sh\n' + parts_case +
         'if [ "$*" = "show -p ActiveState --value awg-core" ]; then echo "systemctl $*" >> "$CALLS"; '
         'n=$(cat "$CALLS.act" 2>/dev/null || echo 0); echo $((n + 1)) > "$CALLS.act"; '
         '[ "$n" -eq 0 ] && echo activating || echo deactivating; exit 0; fi\n'
         f'exec "{real}" "$@"\n')
    r = box.run("__update_guard", "--start", env={"CUT_MV_BACK": "install"})
    assert r.returncode == 1, r.stdout + r.stderr
    _left(box, r)
    log = box.log()
    stops = _stops(log)
    hold = ["systemctl stop awg-bot", "systemctl stop awg-agent", "systemctl stop --no-block awg-core"]
    if parts == "boot":
        assert stops == hold, log
    else:
        assert stops == hold[:2] + hold, log
    stop = log.index("systemctl stop --no-block awg-core")
    # выход раньше задания останова дал бы ExecStart на смеси — процесс ждёт, пока юнит в activating
    assert log[stop + 1:] == ["systemctl show -p ActiveState --value awg-core"] * 2, log
    real.rename(box.bin / "systemctl")
    box.start()
    _back(box, before)


def test_a_step_out_that_does_not_finish_puts_back_what_went_and_is_not_written(tmp_path):
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "mid"})
    was = _tree(box.inst, (".prev-code",))
    box.calls.write_text("", encoding="utf-8")
    r = box.run("__update_guard", "--start", env={"CUT_MV_DROP": "awgbot"})
    assert r.returncode == 1 and box.journal().is_file(), r.stdout + r.stderr
    assert "step out" not in box.journal().read_text(encoding="utf-8").splitlines()
    assert _tree(box.inst, (".prev-code",)) == was and not (box.inst / ".drop-code").exists()
    assert [ln for ln in r.stderr.splitlines() if str(box.inst / "awgbot") in ln], r.stderr
    box.start()
    _back(box, before)


def test_a_step_code_that_does_not_finish_is_not_written_and_the_next_pass_brings_the_rest(tmp_path):
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "mid"})
    box.calls.write_text("", encoding="utf-8")
    r = box.run("__update_guard", "--start", env={"CUT_MV_BACK": "install"})
    assert r.returncode == 1, r.stdout + r.stderr
    steps = box.journal().read_text(encoding="utf-8").splitlines()
    assert "step out" in steps and "step code" not in steps, steps
    assert (box.inst / "awgbot").is_dir() and not (box.inst / "install").exists()
    box.start()
    _back(box, before)


def test_an_entry_that_does_not_move_back_stays_in_the_old_code(tmp_path):
    """Перенос назад отказал на одной записи: её единственная копия в .prev-code не убирается вместе с каталогом."""
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_MV": "awgbot install whose"})
    box.calls.write_text("", encoding="utf-8")
    r = box.run("__update_guard", "--start", env={"CUT_MV_BACK": "install"})
    assert r.returncode == 1, r.stdout + r.stderr
    assert (box.inst / ".prev-code" / "install" / "awg.lock").is_file(), "остаток прежнего кода убран"
    assert box.journal().is_file()


def test_an_update_handed_to_the_engine_finds_the_archive_in_the_install_folder(tmp_path):
    """`awg-bot update` без пути над прерванным планом идёт кодом исполнителя (его каталог — не каталог установки):
    архив, лежащий в каталоге установки, он находит так же."""
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_MV": "awgbot"})       # без step moved: каталог установки возврат не метёт
    shutil.copy(box.tgz("3.4.3", "fourth"), box.inst / "awg-bot.tgz")
    r = box.run("update")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.whose() == "fourth" and box.guard()["VERSION"] == "3.4.3"


def test_a_temporary_folder_that_does_not_go_does_not_stop_the_update(tmp_path):
    box, _ = _stacked(tmp_path)
    r = box.run("update", str(box.tgz("3.4.3", "fourth")), env={"CUT_RM": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.whose() == "fourth" and box.guard()["VERSION"] == "3.4.3"


# ── сигнал установщику — обычный выход, ловушка возвращает ──────────────────

_SIGS = {"INT": 130, "TERM": 143, "HUP": 129, "PIPE": 141}

# вторая половина: точка обрыва — шаг перед сторожем (окружение уже новое); FIRST_HALF — то же в первой
# половине на останове частей (план лежит, части стоят, перенос не начат)
_SECOND = 'if [ "${1:-}" = "__post_update" ]; then ensure_host_autostart() { %s; }; fi'
_FIRST = 'if [ "${1:-}" = "update" ]; then parts_down() { %s; }; fi'


def _back_signalled(box: _Plan, before: dict, r: subprocess.CompletedProcess, code: int, *,
                    words: bool = True) -> None:
    """Прерванное обновление кончилось прежней версией: код выхода — обрыва, строка с ним, дерево и окружение
    прежние, части подняты, следов возврата и отметок нет."""
    assert r.returncode == code, r.stdout + r.stderr
    if words:
        assert f"обновление прервалось (код {code})" in r.stderr, r.stderr
    log = box.log()
    assert "systemctl start awg-agent" in log and "systemctl start awg-bot" in log, log
    assert _tree(box.inst, (".prev-code",)) == before["tree"]
    assert os.readlink(box.inst / "venv") == before["venv"]
    for name in (".prev-code", ".drop-code", NEW_SCRIPT):
        assert not (box.inst / name).exists(), name
    for name in ("prev-return", "prev-return.run", "update-post", "update-running"):
        assert not (box.root / name).exists(), name


def test_a_terminal_closed_while_the_second_half_trap_runs_still_returns_the_old_version(tmp_path):
    """Ctrl-C во второй половине, затем вывод закрыт посреди ловушки (на останове частей): отказ записи строки
    не роняет ловушку — прежняя версия возвращается, части поднимаются."""
    box, before = _stacked(tmp_path)
    box.hook('if [ "${1:-}" = "__post_update" ]; then '
             'ensure_host_autostart() { AGAIN=1; kill -INT $$; }; '
             'eval "_was_parts_stop() $(declare -f parts_stop | tail -n +2)"; '
             'parts_stop() { if [ -n "${AGAIN:-}" ]; then AGAIN=""; printf "%s\\n" closed >> "$CALLS"; '
             'exec 1>&"$BROKEN_OUT" 2>&"$BROKEN_OUT"; fi; _was_parts_stop "$@"; }; fi')
    box.calls.write_text("", encoding="utf-8")
    read_fd, write_fd = os.pipe()                     # труба без читателя: запись в неё отказывает (EPIPE)
    broken = fcntl.fcntl(write_fd, fcntl.F_DUPFD, 32)
    os.close(read_fd)
    os.close(write_fd)
    try:
        r = box.run("update", str(box.tgz("3.4.3", "fourth")), env={"BROKEN_OUT": str(broken)}, pass_fds=(broken,))
    finally:
        os.close(broken)
    assert "closed" in box.log()
    _back_signalled(box, before, r, 130, words=False)


@pytest.mark.parametrize("sig", list(_SIGS))
def test_a_signal_to_the_installer_in_the_first_half_returns_the_old_version(tmp_path, sig):
    """Сигнал одному установщику, пока он ждёт копию нового кода: без обработчика INT выбрасывается (обновление
    доходит до конца), TERM и HUP убивают с `$?` = 0 в ловушке — она выходила, ничего не вернув."""
    box, before = _stacked(tmp_path)
    box.calls.write_text("", encoding="utf-8")
    r = box.run("update", str(box.tgz("3.4.3", "fourth")),
                env={"CUT_CP": "before", "CUT_HOW": "sig", "CUT_SIG": sig})
    _back_signalled(box, before, r, _SIGS[sig])
    assert not (box.data / "update-aborted").exists()


@pytest.mark.parametrize("sig", list(_SIGS))
def test_a_signal_in_the_second_half_returns_the_old_version(tmp_path, sig):
    box, before = _stacked(tmp_path)
    box.hook(_SECOND % f"kill -{sig} $$; echo survived >> \"$CALLS\"")
    box.calls.write_text("", encoding="utf-8")
    r = box.run("update", str(box.tgz("3.4.3", "fourth")))
    assert "survived" not in box.log()
    _back_signalled(box, before, r, _SIGS[sig])
    assert '"reverted"' in (box.data / "update-aborted").read_text(encoding="utf-8")


def test_ctrl_c_to_the_group_returns_the_old_version(tmp_path):
    """Как Ctrl-C в терминале: INT всей группе, пока установщик ждёт долгого потомка."""
    box, before = _stacked(tmp_path)
    flag = tmp_path / "copying"
    box.calls.write_text("", encoding="utf-8")
    proc = box.popen("update", str(box.tgz("3.4.3", "fourth")),
                     env={"CUT_CP": "before", "CUT_HOW": "group", "CUT_FLAG": str(flag)})
    try:
        until = time.monotonic() + 30
        while not flag.exists():
            assert proc.poll() is None and time.monotonic() < until, "копия не началась"
            time.sleep(0.05)
        os.killpg(proc.pid, signal.SIGINT)
        out, err = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    _back_signalled(box, before, subprocess.CompletedProcess(proc.args, proc.returncode, out, err), 130)


@pytest.mark.parametrize("half", ["first", "second"])
def test_an_exit_with_code_zero_under_the_trap_still_returns(tmp_path, half):
    """Взведённая ловушка — всегда обрыв: успешный путь снимает её сам."""
    box, before = _stacked(tmp_path)
    if half == "first":
        box.hook(_FIRST % "exit 0")
    else:
        box.hook('if [ "${1:-}" = "__post_update" ]; then ensure_ping() { exit 0; }; fi')
    box.calls.write_text("", encoding="utf-8")
    r = box.run("update", str(box.tgz("3.4.3", "fourth")))
    _back_signalled(box, before, r, 0)


def test_a_second_ctrl_c_does_not_cut_the_return_of_the_second_half(tmp_path):
    box, before = _stacked(tmp_path)
    # второй INT — на первом шаге ловушки (останов частей), до плана возврата
    box.hook('if [ "${1:-}" = "__post_update" ]; then '
             'ensure_host_autostart() { AGAIN=1; kill -INT $$; }; '
             'eval "_was_parts_stop() $(declare -f parts_stop | tail -n +2)"; '
             'parts_stop() { if [ -n "${AGAIN:-}" ]; then AGAIN=""; kill -INT $$; fi; _was_parts_stop "$@"; }; fi')
    box.calls.write_text("", encoding="utf-8")
    r = box.run("update", str(box.tgz("3.4.3", "fourth")))
    _back_signalled(box, before, r, 130)


@pytest.mark.parametrize("half", ["first", "second"])
def test_a_closed_terminal_does_not_cut_the_return(tmp_path, half):
    """Закрытый терминал: записи в вывод и в поток ошибок отказывают, оболочка получает HUP. Первая строка
    ловушки — проба вывода; без неё ловушка падала на ней под `set -e`. Вывода нет — сверка по файлам и журналу
    вызовов (bash 3.2 отказавшую запись держит в буфере — О-861)."""
    box, before = _stacked(tmp_path)
    cut = ('printf "%s\\n" cut >> "$CALLS"; exec 1>&"$BROKEN_OUT" 2>&"$BROKEN_OUT"; kill -HUP $$; '
           'echo survived >> "$CALLS"')
    box.hook((_FIRST if half == "first" else _SECOND) % cut)
    box.calls.write_text("", encoding="utf-8")
    read_fd, write_fd = os.pipe()
    broken = fcntl.fcntl(write_fd, fcntl.F_DUPFD, 32)
    os.close(read_fd)
    os.close(write_fd)
    try:
        r = box.run("update", str(box.tgz("3.4.3", "fourth")), env={"BROKEN_OUT": str(broken)},
                    pass_fds=(broken,))
    finally:
        os.close(broken)
    log = box.log()
    assert "cut" in log and "survived" not in log, log
    _back_signalled(box, before, r, 129, words=False)


# ── цепочка: следующее звено на диске раньше, чем снято прежнее ──────────────

def test_the_new_code_is_on_disk_before_the_script_takes_its_place(tmp_path):
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", at="update_post_mark")
    log = box.log()
    flushed = [c for c in log if c.startswith(f"sync -f {box.inst} ")]
    assert any(c.endswith("new=1 post=0 guard=0") for c in flushed), log


def test_the_mark_of_the_second_half_is_flushed_before_its_rename(tmp_path):
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", at="prev_return_gone")
    log = box.log()
    assert f"sync -- {box.root}/update-post.part new=0 post=0 guard=0" in log, log
    assert any(c.startswith(f"sync -f {box.inst} {box.root} ") and "post=1" in c for c in log), log


def test_the_guard_is_on_disk_before_the_mark_of_the_second_half_goes(tmp_path):
    box, _ = _stacked(tmp_path)
    box.update("3.4.3", "fourth")
    log = box.log()
    assert f"sync -- {box.root}/update-guard.part new=0 post=1 guard=1" in log, log
    assert f"sync -f {box.root} new=0 post=1 guard=0" in log, log
    guard = (box.root / "update-guard").read_text(encoding="utf-8")
    assert guard.startswith("VERSION=3.4.3\nPREV=3.4.2\n") and "HOLD=" in guard


# ── двери ────────────────────────────────────────────────────────────────────

def test_an_update_over_a_cut_plan_returns_then_updates(tmp_path):
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "mid"})
    r = box.update("3.4.3", "fourth")
    assert "обновление до v3.4.3 прервано — возвращаю v3.4.2" in r.stderr, r.stderr
    assert box.whose() == "fourth" and box.whose(box.inst / ".prev-code") == "third"
    assert not box.journal().exists() and box.guard()["VERSION"] == "3.4.3"


@pytest.mark.parametrize("door", ["update", "rollback", "__update_revert"])
def test_a_door_over_a_plan_that_does_not_come_back_refuses_and_starts_nothing(tmp_path, door):
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "mid"})
    args = {"update": ("update", str(box.tgz("3.4.4", "fifth"))), "rollback": ("rollback",),
            "__update_revert": ("__update_revert",)}[door]
    box.calls.write_text("", encoding="utf-8")
    r = box.run(*args, env={"CUT_MV_BACK": "install"})
    assert r.returncode == 1, r.stdout + r.stderr
    _left(box, r)
    assert box.whose() != "fifth" and not (box.root / "update-guard").exists()
    if door != "__update_revert":                     # отказ называет прерванное обновление, а не «журнал цел»
        assert "v3.4.3" in r.stderr.strip().splitlines()[-1], r.stderr


# ── status над лежащим планом: строки о нём, без версии и инструмента агента, ничего не трогая ──

# части активны: код 1 — только от плана
_STATUS_HOOK = ('am_root() { :; }\ncli_tool() { echo "cli_tool $*" >> "$CALLS"; }\n'
                'systemctl() { if [[ "$1" == is-active ]]; then echo active; return 0; fi; command systemctl "$@"; }')
_PLAN_WORDS = re.search(r'^STATUS_PLAN_WORDS="([^"]+)"', (LIB_DIR / "prevreturn.sh").read_text(encoding="utf-8"),
                        re.M).group(1)


def _status(box: _Plan) -> tuple[subprocess.CompletedProcess, dict, list[str]]:
    """status от root (инструмент агента — заглушкой в журнал вызовов): ответ, каталог установки и состояние
    хоста до вызова, вызовы."""
    box.hook(_STATUS_HOOK)
    before = {"tree": _tree(box.inst), "root": _tree(box.root)}
    box.calls.write_text("", encoding="utf-8")
    r = box.run("status")
    return r, before, box.log()


def _untouched(box: _Plan, before: dict, log: list[str]) -> None:
    assert _tree(box.inst) == before["tree"] and _tree(box.root) == before["root"]
    assert not [c for c in log if c.split()[:2] in (["systemctl", "start"], ["systemctl", "stop"])], log
    assert not [c for c in log if c.startswith("cli_tool")], log


def test_status_over_a_plan_that_did_not_bring_the_old_code_back_names_it_and_skips_the_agent(tmp_path):
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "mid"})
    box.run("rollback", env={"CUT_MV_BACK": "install"})
    assert box.journal().is_file()
    r, before, log = _status(box)
    assert r.returncode == 1, r.stdout + r.stderr
    said = [ln for ln in r.stdout.splitlines() if _PLAN_WORDS in ln]
    assert len(said) == 1 and "v3.4.3" in said[0] and "v3.4.2" in said[0] and str(box.journal()) in said[0], r.stdout
    tail = r.stdout.splitlines()[r.stdout.splitlines().index(said[0]) + 1:]
    assert tail and "systemctl start awg-core" in tail[0], r.stdout          # что делать — следующей строкой
    assert "No module named" not in r.stdout + r.stderr
    _untouched(box, before, log)


def test_status_over_a_cut_return_names_the_return_and_skips_the_agent(tmp_path):
    """Журнал прерванного возврата (вид rollback; ветка общая для guard, post, revert, rescue):
    строка — о возврате на прежнюю версию, не об обновлении; что делать — следующей строкой."""
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "mid"})
    head = box.journal().read_text(encoding="utf-8")
    assert "WHO=update" in head.splitlines()
    box.journal().write_text(head.replace("WHO=update\n", "WHO=rollback\n", 1), encoding="utf-8")
    r, before, log = _status(box)
    assert r.returncode == 1, r.stdout + r.stderr
    said = [ln for ln in r.stdout.splitlines() if _PLAN_WORDS in ln]
    assert len(said) == 1 and "v3.4.2" in said[0] and str(box.journal()) in said[0], r.stdout
    assert "v3.4.3" not in r.stdout, r.stdout                                  # не строка обновления
    tail = r.stdout.splitlines()[r.stdout.splitlines().index(said[0]) + 1:]
    assert tail and "systemctl start awg-core" in tail[0], r.stdout
    _untouched(box, before, log)


@pytest.mark.skipif(shutil.which("flock") is None, reason="нет flock: замок установки без него не берётся")
def test_status_while_the_install_lock_is_held_does_not_read_the_plan_and_skips_the_agent(tmp_path):
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "mid"})
    with open(box.root / "update-guard.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        r, before, log = _status(box)
    assert r.returncode == 1, r.stdout + r.stderr
    assert str(box.journal()) in r.stdout and _PLAN_WORDS not in r.stdout, r.stdout   # идёт — не «оборвано»
    _untouched(box, before, log)


def test_status_over_a_plan_of_another_form_leaves_it_and_skips_the_agent(tmp_path):
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "mid"})
    box.journal().write_text("WHO=nobody\n", encoding="utf-8")
    r, before, log = _status(box)
    assert r.returncode == 1 and str(box.journal()) in r.stdout and _PLAN_WORDS not in r.stdout, r.stdout
    _untouched(box, before, log)


def test_status_without_a_plan_asks_the_agent_with_the_tree_version(tmp_path):
    box, _ = _stacked(tmp_path)
    r, _, log = _status(box)
    assert "cli_tool status --tree 3.4.2" in log, log
    assert r.returncode == 0 and "3.4.2" in r.stdout and _PLAN_WORDS not in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("point", ["copying", "post-mark-plan-left"])
def test_a_rollback_over_a_cut_plan_says_the_update_is_off_and_goes_its_usual_way(tmp_path, point):
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", **_POINTS[point])
    r = box.run("rollback")
    out = r.stdout + r.stderr
    assert "прерванное обновление до v3.4.3 отменено — стоит v3.4.2" in out, out
    assert "снимка данных прежней версии нет" in out and "доведён" not in out, out
    assert not box.journal().exists() and _tree(box.inst, (".prev-code",)) == before["tree"]
    assert not (box.root / "update-post").exists(), "отметка второй половины пережила возврат по плану"


def test_a_gateway_refuses_update_and_rollback_and_the_service_start_returns(tmp_path):
    from tests5.kit.shell import put_core_env
    box, before = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "mid"})
    put_core_env(box.etc, "gateway")
    r = box.run("__update_guard", "--start", env={"CUT_MV_BACK": "install"})     # прежний код не встал
    assert r.returncode == 1 and box.journal().is_file(), r.stdout + r.stderr
    for args in (("update", str(box.tgz("3.4.3", "fourth"))), ("rollback",)):
        r = box.run(*args)
        assert r.returncode != 0 and box.journal().is_file(), r.stdout + r.stderr
    box.start()
    assert not box.journal().exists() and _tree(box.inst, (".prev-code",)) == before["tree"]


# ── малые доделки: отметка мёртвого установщика, части после убитой второй половины ──

def test_a_stale_mark_of_the_installer_goes_at_service_start(tmp_path):
    box, _ = _stacked(tmp_path)
    (box.root / "update-running").write_text(f"{os.getpid()}\n", encoding="utf-8")   # pid живого чужого процесса
    box.start()
    assert not (box.root / "update-running").exists()


@pytest.mark.skipif(shutil.which("flock") is None, reason="нет flock: замок установки без него не берётся")
def test_the_mark_of_a_live_installer_stays(tmp_path):
    import fcntl
    box, _ = _stacked(tmp_path)
    (box.root / "update-running").write_text("4242\n", encoding="utf-8")
    with open(box.root / "update-guard.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        box.start()
    assert (box.root / "update-running").read_text(encoding="utf-8") == "4242\n"


_PARTS = ("update-post.part", "update-guard.part", "prev-return.part")


def test_unfinished_temporary_marks_go_at_service_start(tmp_path):
    box, _ = _stacked(tmp_path)
    for name in _PARTS:
        (box.root / name).write_text("VERSION=3.4.3\n", encoding="utf-8")
    box.start()
    assert [n for n in _PARTS if (box.root / n).exists()] == []


@pytest.mark.skipif(shutil.which("flock") is None, reason="нет flock: замок установки без него не берётся")
def test_temporary_marks_of_a_live_installer_stay(tmp_path):
    import fcntl
    box, _ = _stacked(tmp_path)
    for name in _PARTS:
        (box.root / name).write_text("VERSION=3.4.3\n", encoding="utf-8")
    with open(box.root / "update-guard.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        box.start()
    assert [n for n in _PARTS if (box.root / n).exists()] == list(_PARTS)


_UNREAD = "не читается часть install/lib"


@pytest.mark.parametrize("journal", [False, True])
def test_a_missing_part_is_named_after_the_shell_line(tmp_path, journal):
    """Нечитаемая часть роняет разбор строкой bash — следом строка, что код неполон и что делать."""
    box, _ = _stacked(tmp_path)
    (box.inst / "install" / "lib" / "rollback.sh").unlink()
    if journal:                                       # журнал без исполнителя: передавать некому
        box.journal().write_text("WHO=update\n", encoding="utf-8")
    r = box.run("__update_guard", "--start")
    assert r.returncode != 0
    line = [ln for ln in r.stderr.splitlines() if _UNREAD in ln]
    assert len(line) == 1, r.stderr
    assert ("awg-core" in line[0]) is journal, line


@pytest.mark.parametrize("sig, code", [("TERM", 143), ("HUP", 129), ("INT", 130)])
def test_a_signal_while_reading_the_parts_is_not_called_an_incomplete_code(tmp_path, sig, code):
    """Сигнал посреди чтения целого кода (останов службы хоста во время её ExecStartPre) — выход 128+N
    без строки о неполном коде."""
    box, _ = _stacked(tmp_path)
    with (box.inst / "install" / "lib" / "prevgw.sh").open("a", encoding="utf-8") as f:
        f.write(f"kill -{sig} $$\n")
    r = box.run("__update_guard", "--start")
    assert r.returncode == code and _UNREAD not in r.stderr + r.stdout, (r.returncode, r.stderr)


def test_a_whole_code_says_nothing_about_parts(tmp_path):
    """Ловушка чтения частей снята после чтения: прочие выходы, удачные и нет, этой строки не говорят."""
    box, _ = _stacked(tmp_path)
    r = box.start()
    assert _UNREAD not in r.stderr + r.stdout
    r = box.run("__no_such_verb")
    assert r.returncode != 0 and _UNREAD not in r.stderr + r.stdout, r.stderr


def test_a_killed_second_half_gets_the_parts_up_at_a_plain_service_start(tmp_path):
    """Вторая половина убита без перезагрузки: агент и бот стоят, их запуска никто не ждёт —
    `systemctl start awg-core` поднимает и их."""
    box, before = _stacked(tmp_path)
    box.hook('if [ "${1:-}" = "__post_update" ] && [ -n "${CUT_POST:-}" ]; then ensure_host_autostart() { kill -9 $$; }; fi')
    box.cut("3.4.3", "fourth", env={"CUT_POST": "1"})
    _exe(box.bin / "systemctl", '#!/bin/sh\necho "systemctl $*" >> "$CALLS"\n'
         'case "$1 $3" in "is-active "*.timer) exit 3 ;; "is-active awg-agent"|"is-active awg-bot") exit 3 ;; esac\nexit 0\n')
    box.start()
    assert "systemctl start --no-block awg-agent" in box.log(), box.log()
    assert box.whose() == "third"


def test_an_empty_script_beside_the_old_code_never_takes_the_place_of_a_whole_one(tmp_path):
    """Прежний код без непустого скрипта — неполон: по пути юнита остаётся целый скрипт."""
    box, _ = _stacked(tmp_path)
    box.cut("3.4.3", "fourth", env={"CUT_CP": "before"})
    (box.inst / ".prev-code" / "awg-bot.sh").write_bytes(b"")
    box.calls.write_text("", encoding="utf-8")
    box.run("__update_guard", "--start")
    assert (box.inst / "awg-bot.sh").read_bytes() == box.code("third")
