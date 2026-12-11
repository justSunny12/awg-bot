"""`awg-bot gw-kit --stdout`: поставка для шлюза — только из пары выпуска установки, исходники AmneziaWG по
`awg.lock` (кэш сервера, нет там — загрузка), сверка выпуска с командой подключения у агента; исполнение шапки
кита над подставным установщиком; обёртка `awg-bot.sh` — только `--stdout` и не на шлюзе.

Цена ошибки: кит из чужого архива или с подписью, которую шлюз отвергнет, — шлюз без возможности обновиться;
исходники мимо `awg.lock` — ядро не той версии; кит на выпуск, на который команда подключения шлюз не ставит, —
отказ уже на шлюзе; токен в argv установщика — в списке процессов; двоичный поток в терминал.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest
from nacl.signing import SigningKey

from awgbot.agent.serve import ACTORS, CLASSES
from awgbot.agent.updates import api as updates_api
from awgbot.core import verify
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.inproc import InProc
from tests5.kit.shell import core_funcs, core_globals, etc_globals, fake_cmd, flat, put_core_env, sh_func, tmp_env
from tools import agentcli
from tools import gwkit as cli
from tools.gwkit_fetch import FetchError

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"
VER = "5.0.1"
SEED = bytes([0x41]) * 32                          # ключ «выпуска» этой установки
STRANGER = bytes([0x42]) * 32
TOOLS = b"DUMMY amneziawg-tools tarball\n"
MODULE = b"DUMMY amneziawg kernel module tarball\n"
TOOLS_URL = "https://github.com/amnezia-vpn/amneziawg-tools/archive/refs/tags/v3.1.1.tar.gz"
MODULE_URL = "https://github.com/amnezia-vpn/amneziawg-linux-kernel-module/archive/refs/tags/v3.1.2.tar.gz"
SRC = {"amneziawg-tools-3.1.1.tar.gz": TOOLS, "amneziawg-linux-kernel-module-3.1.2.tar.gz": MODULE}
INSTALLER = (b'#!/bin/bash\nd="$(cd "$(dirname "$0")/.." && pwd)"\n'
             b'{ echo "ARGS $*"; echo "TOKEN ${AWG_JOIN_TOKEN:-}"; '
             b'[ -f "$d/../awg-bot.tgz.sig" ] && echo "SIG $(cat "$d/../awg-bot.tgz.sig")"; '
             b'[ -f "$d/../awg-bot.tgz" ] && echo "TGZ beside"; '
             b'ls "$d" | grep -q "^awg-bot.tgz" && echo "TGZ in-tree"; true; } > "$KIT_LOG"\n')


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _archive(version: str = VER) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, data in (("./awgbot/__version__.py", f'__version__ = "{version}"\n'.encode()),
                           ("./install/awg-bot-install.sh", INSTALLER)):
            info = tarfile.TarInfo(path)
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _sign(data: bytes, seed: bytes = SEED) -> bytes:
    key = SigningKey(seed)
    version, sha = verify.archive_version(io.BytesIO(data)), _sha(data)
    doc = {"v": 1, "key": verify.key_id(bytes(key.verify_key)), "version": version, "sha256": sha,
           "sig": base64.b64encode(key.sign(verify.message(version, sha)).signature).decode()}
    return (json.dumps(doc, separators=(",", ":")) + "\n").encode()


def _root(tmp_path: Path, *, pair: bool = True, sig: bool = True, version: str = VER, seed: bytes = SEED,
          keys: bool = True) -> Path:
    root = tmp_path / "opt"
    (root / "awgbot" / "core" / "keys").mkdir(parents=True)
    (root / "install").mkdir()
    (root / "awgbot" / "__version__.py").write_text(f'__version__ = "{VER}"\n', encoding="utf-8")
    if keys:
        pub = base64.b64encode(bytes(SigningKey(SEED).verify_key)).decode()
        (root / "awgbot" / "core" / "keys" / "main.pub").write_text(pub + "\n", encoding="ascii")
    (root / "install" / "awg.lock").write_text(
        "# манифест\nAWG_GENERATION=1\n\nAWG_MODULE_TAG=v3.1.2\n"
        f"AWG_MODULE_URL={MODULE_URL}\nAWG_MODULE_SHA256={_sha(MODULE).upper()}\n"
        f"AWG_TOOLS_TAG=v3.1.1\nAWG_TOOLS_URL={TOOLS_URL}\nAWG_TOOLS_SHA256={_sha(TOOLS)}\n", encoding="utf-8")
    if pair:
        rel = root / ".release"; rel.mkdir()
        code = _archive(version)
        (rel / "awg-bot.tgz").write_bytes(code)
        if sig:
            (rel / "awg-bot.tgz.sig").write_bytes(_sign(code, seed))
    return root


def _cache(tmp_path: Path, **over: bytes) -> Path:
    cache = tmp_path / "awg-src"; cache.mkdir(exist_ok=True)
    for name, blob in {**SRC, **over}.items():
        (cache / name).write_bytes(blob)
    return cache


class Updates(updates_api.Api):
    def __init__(self, target: str | None) -> None:
        self.target, self.calls = target, 0

    def gw_target(self, release: str = "") -> str | None:
        self.calls += 1
        return self.target


def _agent(target: str | None) -> tuple[agentcli.Keyed, Updates]:
    impl = Updates(target)
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"cli"}), actor_rules=ACTORS)
    disp.add("updates", updates_api.Api, impl, clients={"updates.gw_target": CLASSES}, only=frozenset({"gw_target"}))
    return agentcli.Keyed(InProc(disp, client="cli", part="cli", via="agent"), SOCK, sleep=lambda _s: None), impl


class Gone:
    via = "agent"

    def __init__(self, code: str = "unavailable") -> None:
        self.code = code

    def call(self, method, params=None, **_kw):
        raise RemoteError(self.code, {"why": "connect"} if self.code == "unavailable" else {}, via="agent")


class Net:
    def __init__(self, blobs: dict[str, bytes] | None = None) -> None:
        self.blobs, self.asked = blobs or {}, []

    def __call__(self, url: str) -> bytes:
        self.asked.append(url)
        if url not in self.blobs:
            raise FetchError("нет соединения")
        return self.blobs[url]


def _run(capsys, root: Path, cache: Path, *, target: str | None = VER, gone: str = "", net: Net | None = None,
         gw_cache: str = "/var/lib/awg-core/awg-src"):
    caller = agentcli.Keyed(Gone(gone), SOCK) if gone else _agent(target)[0]  # type: ignore[arg-type]
    rc = cli.main(["--stdout", "--cache", str(cache)], caller=caller, root=root, get=net or Net(), gw_cache=gw_cache)
    got = capsys.readouterr()
    return rc, got.out.encode("utf-8"), got.err


def _blocks(kit: bytes) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    name, buf = None, []
    for line in kit.decode("utf-8").splitlines():
        if line.startswith(cli.MARK):
            name, buf = line[len(cli.MARK):], []
        elif line == cli.END and name is not None:
            out[name] = base64.b64decode("".join(buf)); name = None
        elif name is not None:
            buf.append(line)
    return out


# ── кит из пары ─────────────────────────────────────────────────────────────

def test_the_kit_carries_the_pair_and_the_locked_sources_byte_for_byte(capsys, tmp_path):
    root = _root(tmp_path)
    rc, out, err = _run(capsys, root, _cache(tmp_path))
    assert rc == agentcli.RC_OK, err
    assert out.startswith(b"#!/bin/sh\n")
    assert _blocks(out) == {**SRC, "awg-bot.tgz": (root / ".release" / "awg-bot.tgz").read_bytes(),
                            "awg-bot.tgz.sig": (root / ".release" / "awg-bot.tgz.sig").read_bytes()}


def test_a_pair_without_a_signature_gives_a_kit_without_one_and_says_so(capsys, tmp_path):
    rc, out, err = _run(capsys, _root(tmp_path, sig=False), _cache(tmp_path))
    assert rc == agentcli.RC_OK, err
    assert set(_blocks(out)) == {*SRC, "awg-bot.tgz"}
    assert err.strip() == cli.UNSIGNED, "о наборе без подписи не сказано"


@pytest.mark.parametrize("kw", [{"seed": STRANGER}, {"version": "5.0.0"}], ids=["foreign-signature", "other-version"])
def test_a_refused_pair_names_the_way_out_and_not_a_missing_pair(capsys, tmp_path, kw):
    rc, _out, err = _run(capsys, _root(tmp_path, **kw), _cache(tmp_path))
    assert rc == agentcli.RC_REFUSED and cli.HINT.format(ver=VER) in err and cli.NO_PAIR not in err


@pytest.mark.parametrize("kw", [{"seed": STRANGER}, {"version": "5.0.0"}, {"pair": False}],
                         ids=["foreign-signature", "other-version", "no-pair"])
def test_a_pair_not_of_this_install_is_refused_before_the_agent_and_the_network(capsys, tmp_path, kw):
    net = Net(dict(zip((TOOLS_URL, MODULE_URL), (TOOLS, MODULE))))
    caller, agent = _agent(VER)
    rc = cli.main(["--stdout", "--cache", str(tmp_path / "none")], caller=caller, root=_root(tmp_path, **kw), get=net)
    got = capsys.readouterr()
    assert rc == agentcli.RC_REFUSED and got.err and not got.out
    assert agent.calls == 0 and net.asked == []


def test_an_empty_release_folder_after_a_rollback_is_the_no_pair_refusal(capsys, tmp_path):
    root = _root(tmp_path, pair=False)
    (root / ".release").mkdir()
    rc, out, err = _run(capsys, root, _cache(tmp_path))
    assert rc == agentcli.RC_REFUSED and not out
    assert err.strip().endswith(cli.NO_PAIR) and "Traceback" not in err


def test_without_keys_in_the_install_the_signature_travels_unchecked(capsys, tmp_path):
    rc, out, err = _run(capsys, _root(tmp_path, keys=False, seed=STRANGER), _cache(tmp_path))
    assert rc == agentcli.RC_OK, err
    assert "awg-bot.tgz.sig" in _blocks(out)


# ── исходники AmneziaWG ─────────────────────────────────────────────────────

def test_a_missing_and_a_wrong_cached_tarball_are_told_apart(capsys, tmp_path):
    said = []
    for case, over in (("missing", {}), ("wrong", {"amneziawg-tools-3.1.1.tar.gz": b"DUMMY other\n"})):
        (tmp_path / case).mkdir()
        folder = _cache(tmp_path / case, **over)
        if case == "missing":
            (folder / "amneziawg-tools-3.1.1.tar.gz").unlink()
        rc, _out, err = _run(capsys, _root(tmp_path / case), folder, net=Net({TOOLS_URL: TOOLS}))
        assert rc == agentcli.RC_OK, err
        said.append(err.strip())
    assert all(said) and said[0] != said[1]


@pytest.mark.parametrize("cache", ["missing", "wrong-sha"])
def test_sources_not_in_the_cache_are_fetched_by_the_lock_and_checked(capsys, tmp_path, cache):
    over = {"amneziawg-tools-3.1.1.tar.gz": b"DUMMY other\n"} if cache == "wrong-sha" else {}
    folder = _cache(tmp_path, **over)
    if cache == "missing":
        (folder / "amneziawg-tools-3.1.1.tar.gz").unlink()
    net = Net({TOOLS_URL: TOOLS})
    rc, out, err = _run(capsys, _root(tmp_path), folder, net=net)
    assert rc == agentcli.RC_OK, err
    assert net.asked == [TOOLS_URL], "качалось не то или лишнее"
    assert _blocks(out)["amneziawg-tools-3.1.1.tar.gz"] == TOOLS
    left = folder / "amneziawg-tools-3.1.1.tar.gz"
    assert (left.read_bytes() == b"DUMMY other\n") if cache == "wrong-sha" else not left.exists(), \
        "кэш сервера тронут — его ведёт установщик ядра"


def test_fetched_sources_with_another_sha_are_refused(capsys, tmp_path):
    rc, out, err = _run(capsys, _root(tmp_path), tmp_path / "empty",
                        net=Net({TOOLS_URL: b"DUMMY tampered\n", MODULE_URL: MODULE}))
    assert rc == agentcli.RC_REFUSED and err and not out


def test_sources_that_do_not_download_are_refused(capsys, tmp_path):
    rc, out, err = _run(capsys, _root(tmp_path), tmp_path / "empty", net=Net())
    assert rc == agentcli.RC_REFUSED and err and not out and "Traceback" not in err


def test_a_lock_without_a_source_line_is_refused(capsys, tmp_path):
    root = _root(tmp_path)
    lock = root / "install" / "awg.lock"
    lock.write_text("\n".join(ln for ln in lock.read_text(encoding="utf-8").splitlines()
                              if not ln.startswith("AWG_MODULE_URL")), encoding="utf-8")
    rc, out, err = _run(capsys, root, _cache(tmp_path))
    assert rc == agentcli.RC_REFUSED and "AWG_MODULE_URL" in err and not out


# ── сверка с командой подключения ───────────────────────────────────────────

@pytest.mark.parametrize("target", [VER, f"v{VER}"])
def test_the_join_release_of_the_kit_passes_silently(capsys, tmp_path, target):
    rc, _out, err = _run(capsys, _root(tmp_path), _cache(tmp_path), target=target)
    assert rc == agentcli.RC_OK and not err


def test_another_join_release_is_refused(capsys, tmp_path):
    rc, out, err = _run(capsys, _root(tmp_path), _cache(tmp_path), target="v5.0.2")
    assert rc == agentcli.RC_REFUSED and "5.0.2" in err and not out


@pytest.mark.parametrize(("gone", "line"), [("unavailable", cli.ABSENT), ("denied", cli.DENIED)],
                         ids=["absent", "no-admin"])
def test_an_agent_that_does_not_say_the_join_release_gives_the_kit_with_a_line(capsys, tmp_path, gone, line):
    rc, out, err = _run(capsys, _root(tmp_path), _cache(tmp_path), gone=gone)
    assert rc == agentcli.RC_OK and out.startswith(b"#!/bin/sh") and err.strip() == line


def test_an_agent_that_names_no_join_release_gives_the_kit_silently(capsys, tmp_path):
    rc, out, err = _run(capsys, _root(tmp_path), _cache(tmp_path), target=None)
    assert rc == agentcli.RC_OK and out.startswith(b"#!/bin/sh") and not err


# ── разбор и терминал ───────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [[], ["--stdout"], ["--stdout", "--cache"], ["--file", "--cache", "/x"]])
def test_a_wrong_form_is_usage(capsys, tmp_path, argv):
    assert cli.main(argv, caller=_agent(VER)[0], root=_root(tmp_path)) == agentcli.RC_USAGE
    assert not capsys.readouterr().out


def test_a_terminal_on_stdout_is_refused(capsys, tmp_path, monkeypatch):
    import sys
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    rc, out, err = _run(capsys, _root(tmp_path), _cache(tmp_path))
    assert rc == agentcli.RC_USAGE and not out and err


def test_a_pipe_closed_mid_kit_is_a_refusal_line_not_a_traceback(capsys, tmp_path, monkeypatch):
    import sys

    class Closed:
        def write(self, _b: bytes) -> int:
            raise BrokenPipeError(32, "Broken pipe")

        def flush(self) -> None: ...

    class Pipe:
        buffer = Closed()

        def isatty(self) -> bool:
            return False

    monkeypatch.setattr(sys, "stdout", Pipe())
    rc = cli.main(["--stdout", "--cache", str(_cache(tmp_path))], caller=_agent(VER)[0], root=_root(tmp_path),
                  get=Net())
    err = capsys.readouterr().err
    assert rc == agentcli.RC_REFUSED and err.strip() == cli.BROKEN


# ── шапка кита на шлюзе ─────────────────────────────────────────────────────

def _unpack(tmp_path: Path, kit: bytes, *argv: str) -> tuple[subprocess.CompletedProcess, Path]:
    path = tmp_path / "awg-gw-kit.sh"; path.write_bytes(kit)
    env = tmp_env(tmp_path)
    fake_cmd(Path(env["PATH"].split(":")[0]) / "id", 'echo 0\n')
    if shutil.which("sha256sum", path=env["PATH"]) is None:                  # у шлюза coreutils; на машине разработчика — shasum
        fake_cmd(Path(env["PATH"].split(":")[0]) / "sha256sum", 'exec shasum -a 256 "$@"\n')
    log = tmp_path / "installer.log"
    r = subprocess.run(["sh", str(path), *argv], capture_output=True, text=True, timeout=60,
                       env={**env, "KIT_LOG": str(log)})
    return r, log


def test_the_kit_lays_out_the_sources_and_calls_the_installer_with_the_token_by_environment(capsys, tmp_path):
    gw = tmp_path / "gw" / "awg-src"
    root = _root(tmp_path)
    rc, kit, err = _run(capsys, root, _cache(tmp_path), gw_cache=str(gw))
    assert rc == agentcli.RC_OK, err
    r, log = _unpack(tmp_path, kit, "--join", "AWGJ1.DUMMY", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert {p.name: p.read_bytes() for p in gw.iterdir()} == SRC
    assert oct(gw.stat().st_mode & 0o777) == "0o700"
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[0].split()[1:] == ["--skip-verify", "--yes", "--join"], "токен в argv или флаги не те"
    assert lines[1] == "TOKEN AWGJ1.DUMMY"
    assert lines[2] == "SIG " + (root / ".release" / "awg-bot.tgz.sig").read_text(encoding="utf-8").strip()
    assert "TGZ beside" in lines and "TGZ in-tree" not in lines, "архив с подписью уехал бы в каталог установки"
    assert not list((tmp_path / "tmpdir").iterdir()), "временный каталог распаковки остался"


def _cut_inside(kit: bytes, block: str) -> bytes:
    """Кит, оборванный посреди блока `block` (на середине его base64)."""
    start = kit.index((cli.MARK + block + "\n").encode())
    end = kit.index((cli.END + "\n").encode(), start)
    return kit[:(start + end) // 2]


@pytest.mark.parametrize("block", ["amneziawg-tools-3.1.1.tar.gz", "awg-bot.tgz"], ids=["sources", "archive"])
def test_a_kit_cut_short_touches_nothing_on_the_gateway(capsys, tmp_path, block):
    gw = tmp_path / "gw" / "awg-src"
    rc, kit, err = _run(capsys, _root(tmp_path), _cache(tmp_path), gw_cache=str(gw))
    assert rc == agentcli.RC_OK, err
    r, log = _unpack(tmp_path, _cut_inside(kit, block), "--join", "AWGJ1.DUMMY", "--yes")
    assert r.returncode != 0 and not log.exists() and not gw.parent.exists(), r.stdout + r.stderr
    assert not list((tmp_path / "tmpdir").iterdir()), "временный каталог распаковки остался"
    _whole_kit_works(tmp_path, kit, gw)


def _whole_kit_works(tmp_path: Path, kit: bytes, gw: Path) -> None:
    """Тот же кит целиком в той же обстановке ставит: отказ выше — от обрыва или порчи, не от обстановки."""
    r, log = _unpack(tmp_path, kit, "--join", "AWGJ1.DUMMY", "--yes")
    assert r.returncode == 0 and log.exists() and {p.name for p in gw.iterdir()} == set(SRC), r.stdout + r.stderr


def test_a_kit_with_a_spoiled_block_touches_nothing_on_the_gateway(capsys, tmp_path):
    gw = tmp_path / "gw" / "awg-src"
    rc, kit, err = _run(capsys, _root(tmp_path), _cache(tmp_path), gw_cache=str(gw))
    assert rc == agentcli.RC_OK, err
    blocks = _blocks(kit)
    good = base64.encodebytes(blocks["awg-bot.tgz"])
    bad = base64.encodebytes(blocks["awg-bot.tgz"][:-1] + bytes([blocks["awg-bot.tgz"][-1] ^ 1]))
    assert kit.count(good) == 1
    r, log = _unpack(tmp_path, kit.replace(good, bad), "--join", "AWGJ1.DUMMY", "--yes")
    assert r.returncode != 0 and not log.exists() and not gw.parent.exists(), r.stdout + r.stderr
    _whole_kit_works(tmp_path, kit, gw)


def test_the_kit_head_stops_on_a_signal_and_ends_with_its_mark(capsys, tmp_path):
    rc, kit, _err = _run(capsys, _root(tmp_path), _cache(tmp_path))
    assert rc == agentcli.RC_OK
    text = kit.decode("utf-8")
    assert text.endswith(cli.EOF_MARK + "\n")
    head = text[:text.index("exit 0\n")]
    assert "trap 'exit 1' INT TERM HUP" in head and head.index("tail -n 1") < head.index("mkdir -p")


def test_the_kit_without_a_token_calls_nothing(capsys, tmp_path):
    rc, kit, _err = _run(capsys, _root(tmp_path), _cache(tmp_path), gw_cache=str(tmp_path / "gw"))
    assert rc == agentcli.RC_OK
    r, log = _unpack(tmp_path, kit, "--join")
    assert r.returncode == 2 and not log.exists() and not (tmp_path / "gw").exists()


# ── обёртка ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("role", "args"), [("server", "--stdout"), ("gateway", "--stdout"), ("gateway", ""),
                                            ("gateway", "--file x"), ("server", ""), ("server", "--stdout extra")])
def test_the_wrapper_passes_only_stdout_and_the_cache_and_not_on_a_gateway(tmp_path, role, args):
    put_core_env(tmp_path / "etc", role)
    log = tmp_path / "tool.log"
    src = flat()
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        'SRC_CACHE_DIR="$CORE_STATE_DIR/awg-src"',
        "VERB=gw-kit", 'die() { echo "DIE $*" >&2; exit 1; }', "require_root() { :; }",
        f'cli_tool() {{ echo "$*" >> "{log}"; }}', core_funcs(src),
        *(sh_func(src, n) for n in ("install_role", "is_gateway_role", "server_tool", "cmd_gw_kit")),
        f"cmd_gw_kit {args}"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    if role == "gateway" or args != "--stdout":
        assert r.returncode == 1 and "DIE" in r.stderr and not log.exists()
        assert ("usage" in r.stderr) is (role == "server"), "на шлюзе отказ — ролью, при любых аргументах"
        return
    assert r.returncode == 0, r.stderr
    tool, *rest = log.read_text(encoding="utf-8").split()
    assert tool == "gwkit" and rest[:2] == ["--stdout", "--cache"] and rest[2].endswith("/awg-src")
    assert os.path.isabs(rest[2])
