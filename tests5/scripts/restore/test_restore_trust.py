"""Граница доверия сценария восстановления: всё, что отдал вход слияния (он идёт от пользователя агента), root
разбирает кодом и в каталогах частей ничего не открывает.

Свойства: цели замены у файлов агента — закрытый перечень (файл, положенный агентом под другим именем или в
подкаталог с переводом строки в имени, не становится целью, и жертва вне каталогов частей цела); цель в каталоге
части без её пользователя — отказ `prepare`; член архива — ссылка на файл root или имя с переводом строки — отказ
`merge`, файл root цел; отказ распаковки убирает и то, что вход уже положил рядом с живыми; замок установки
частям не достаётся; коды отказа стенда — те же, что у сценария, и те же, что у договора маркера.
"""
from __future__ import annotations

import io
import json
import tarfile
from typing import get_args

import pytest

from awgbot.agent.backups.model import RestoreCode

from tests5.scripts.restore._stand import CONF_NEW, CONF_OLD, Stand, constants, merge_doc

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


def _raw(regular: dict[str, bytes], special: list[tarfile.TarInfo]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in regular.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for info in special:
            tar.addfile(info)
        doc = json.dumps(merge_doc()).encode()
        info = tarfile.TarInfo("restore-merge.json")
        info.size = len(doc)
        tar.addfile(info, io.BytesIO(doc))
    return buf.getvalue()


def _entry_raw(st: Stand, raw: bytes) -> None:
    (st.t / "entry.tar").write_bytes(raw)
    st._entry(f'''
printf 'DUMMY merged db' > "{st.data}/bot.db.restore-new"
printf 'DUMMY: copy\\n' > "{st.agent_conf}/network.yaml.restore-new"
printf '{{"DUMMY": "ui"}}' > "{st.data}/restore-ui.json.restore-new"
cat "{st.t}/entry.tar"
exit 0
''')


def _live(st: Stand) -> None:
    assert (st.data / "bot.db").read_bytes() == b"DUMMY live db"
    assert (st.agent_conf / "network.yaml").read_text() == "DUMMY: live\n"
    assert (st.bot_conf / "display.yaml").read_text() == "DUMMY: live\n"
    assert (st.awg / "awg0.conf").read_text() == CONF_OLD
    assert st.leftovers() == [], st.leftovers()


def test_a_file_the_agent_laid_outside_the_closed_list_is_never_a_target(st):
    victim = st.t / "victim"
    victim.write_text("DUMMY root file\n")
    bad = st.agent_conf / "x\n" / (str(victim).lstrip("/") + ".restore-new")
    bad.parent.mkdir(parents=True)
    bad.write_text("DUMMY")
    (st.agent_conf / "evil.restore-new").write_text("DUMMY")
    assert st.run().returncode == 0
    assert victim.read_text() == "DUMMY root file\n" and sorted(st.t.glob("victim*")) == [victim]
    assert not (st.agent_conf / "evil").exists(), "файл вне перечня поставлен на место"
    assert (st.agent_conf / "network.yaml").read_text() == "DUMMY: copy\n"


def test_a_target_in_a_part_directory_without_its_user_is_refused(st):
    assert st.run(extra='getent() { [[ "$2" == awg-agent ]]; }').returncode == 1
    assert st.marker("restore-failed.json")["code"] == "prepare"
    assert not [c for c in st.calls if c.startswith(("sh -c", "mv "))], st.calls
    _live(st)


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_a_link_member_to_a_root_file_is_refused_and_the_file_is_intact(st, kind):
    secret = st.t / "root-secret"
    secret.write_text("DUMMY ROOT SECRET\n")
    info = tarfile.TarInfo("bot/display.yaml")
    info.type, info.linkname = (tarfile.SYMTYPE if kind == "symlink" else tarfile.LNKTYPE), str(secret)
    _entry_raw(st, _raw({"awg/awg0.conf": CONF_NEW.encode()}, [info]))
    assert st.run().returncode == 1
    assert st.marker("restore-failed.json")["code"] == "merge"
    assert secret.read_text() == "DUMMY ROOT SECRET\n"
    _live(st)


def test_a_member_name_with_a_newline_is_refused(st):
    _entry_raw(st, _raw({"awg/awg0.conf\n": CONF_NEW.encode()}, []))
    assert st.run().returncode == 1
    assert st.marker("restore-failed.json")["code"] == "merge"
    _live(st)


def test_a_refused_unpack_removes_what_the_entry_already_laid(st):
    """Вход положил файлы агента и отдал архив не по форме: рядом с живыми не остаётся ничего."""
    _entry_raw(st, _raw({"awg/../x.conf": b"DUMMY"}, []))
    assert st.run().returncode == 1
    _live(st)
    gone = [c for c in st.calls if c.startswith("runuser awg-agent rm -f") and c.endswith(".restore-new")]
    assert any("network.yaml.restore-new" in c for c in gone) and any("bot.db.restore-new" in c for c in gone), gone


def test_the_parts_do_not_inherit_the_installer_lock(st):
    r = st.run(extra='exec 9>"$T/lock"',
               call="part_run awg-agent sh -c '[ -e /dev/fd/9 ] && echo LEAK || echo CLOSED'; [ -e /dev/fd/9 ] && echo MINE")
    assert r.stdout.split() == ["CLOSED", "MINE"], r.stdout + r.stderr


def test_the_refusal_codes_are_one_list():
    """Стенд берёт постоянные из текста сценария; коды — ровно коды маркера отказа по договору."""
    line = next(ln for ln in constants().splitlines() if ln.startswith("RESTORE_KNOWN="))
    known = set(line.split("=", 1)[1].strip('"').split())
    assert known == set(get_args(RestoreCode)) - {""}, known ^ (set(get_args(RestoreCode)) - {""})
