"""gw.py — сторона шлюза: скрипт обвязки `routing-gw-setup.sh` под core.

Три дела агента, которые прежде звали скрипт сами: конфиг линка
(`--link-apply`), транзакция аплинка (`--uplink`, затем `--uplink-commit` или
`--uplink-revert` под одним замком) и сопряжение (`--join`, затем `--apply`).
Конфиг приходит параметрами — строками по белому списку `gw-wg-allow.list`
(`common/wgconf`): core собирает текст сам, кладёт во временный файл своего
каталога состояния (0600) и отдаёт скрипту путём; текст с канала до core не
доходит. Окружение скрипта — из строк юнита обвязки, которые core читает сам
(скрипт обычно получает его от юнита; к этому моменту строки уже переписаны
под документ, и проверки скрипта сверяют ровно то, с чем стартует обвязка),
сверх них — что назвал агент (`extra`: при сопряжении юнита ещё нет).
Итог прогона — удался ли, строка-итог (`link: …`, `uplink: …`) и хвост
вывода для человека; отказ скрипта — не отказ операции, а `ok=False` с
причиной: решает агент.
"""
from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path
from typing import Final, Mapping

from awgbot.common import timeouts, wgconf
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.link.model import OUT_MAX, Conf, EnvLine, Script, Transfer
from awgbot.core.os.host import Host
from awgbot.core.unit import api as unit_api
from awgbot.core.unit.model import GW_UNIT, UnitEnvLine
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

SCRIPT: Final = "routing-gw-setup.sh"
RSV_SCRIPT: Final = "reserve-gw-setup.sh"
RSV_IF: Final = "awgrsv"
READ_S: Final = timeouts.LOCAL_READ - 1.0
RSV_S: Final = timeouts.LOCAL_SCRIPT * 3 / 4       # линк к резерву: до 90 с (прежде 120 — класс операции 120)
_RSV_SOURCES: Final = re.compile(r"[0-9./,]{0,1024}")
UNIT_KEYS: Final = ("CLIENT_SUBNET", "LINK_IF", "ADMIN_IPS", "LAN_MODE", "LAN_SUBNETS", "RESOLVER", "PEER_LAN_NETS",
                    "LINK_CHANNEL_PORT", "GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY", "TG_MARK", "UPLINK_TABLE")
EXTRA_KEYS: Final = frozenset({*UNIT_KEYS, "IFACE_NETS", "HOST_CONF_DIR", "JOIN_FINISH", "LINK_CHECK_KIND"})
_ENV_VALUE: Final = re.compile(r"[A-Za-z0-9 ._:/+=,-]{0,1024}")     # значения — в окружение скрипта: без кавычек и переводов строк
LINK_S: Final = timeouts.LOCAL_SCRIPT * 3 / 4         # --link-apply: syncconf или down/up — до 90 с
UPLINK_S: Final = timeouts.LOCAL_SCRIPT * 3 / 4       # --uplink*: stop/start юнита аплинка
JOIN_S: Final = timeouts.LOCAL_SCRIPT * 3 / 4
RECOVER_WAIT_S: Final = 5.0                           # конец транзакции без её начала ждёт замок не дольше
BEGIN_S: Final = timeouts.LOCAL_SCRIPT - 5.0          # бюджет начала транзакции аплинка целиком: замок, юнит, скрипт
WAIT_MAX: Final = 20.0                                # замка ждут не дольше (кнопка «Применить» ждёт столько же)
SCRIPT_MIN_S: Final = 10.0                            # меньше этого скрипту не оставляем — отказ без запуска
HOW_RE: Final = re.compile(r"^(link|uplink): (.+)$", re.M)


def render(conf: Conf) -> str:
    """Текст конфига по строкам параметров; ключ вне белого списка, две секции
    одного вида без номера, не те секции — `invalid`."""
    out = wgconf.Conf()
    by_index: dict[tuple[str, int], list[tuple[str, str]]] = {}
    order: list[tuple[str, int]] = []
    for line in conf.lines:
        key = (line.section, int(line.index))
        if key not in by_index:
            by_index[key] = []
            order.append(key)
        by_index[key].append((line.key, line.value))
    for section, _i in order:
        out.sections.append((section, by_index[(section, _i)]))
    out.stamp = conf.stamp
    try:
        if any(section not in wgconf.SECTIONS for section, _i in order):
            raise wgconf.WgConfError("секция не из конфига интерфейса")
        wgconf.check_keys(out, conf.kind)
        return wgconf.render(out, conf.kind, stamp=conf.stamp)
    except wgconf.WgConfError as e:
        log.info("конфиг %s не по белому списку: %s", conf.kind, e)   # причина — в журнал: в отказе только слово
        raise invalid("conf", "whitelist") from None


class GwLink:
    def __init__(self, host: Host, units: unit_api.Api, lock: ApplyLock, *, scripts: str | None, state: Path,
                 link_if: str = "awglink", conf_dir: str = "/etc/amnezia/amneziawg") -> None:
        """`scripts` — каталог скрипта обвязки (с косой чертой на конце); нет —
        операции отказывают `unavailable`. `state` — каталог для временных файлов
        конфигов. `link_if`/`conf_dir` — умолчания окружения скрипта."""
        self._host: Final = host
        self._units: Final = units
        self._lock: Final = lock
        self._scripts: Final = scripts
        self._tmp: Final = state / "link"
        self._link_if: Final = link_if
        self._conf_dir: Final = conf_dir
        self._uplink: str | None = None               # интерфейс идущей транзакции аплинка

    # ── команды ──────────────────────────────────────────────────────────────
    def link_apply(self, conf: Conf, iface_nets: tuple[str, ...], extra: tuple[EnvLine, ...]) -> Script:
        env = self._env()
        env["IFACE_NETS"] = " ".join(iface_nets)
        env.update(_extra(extra))
        with self._conf_file("link", conf) as path:
            return self._run(["--link-apply", path], env, LINK_S)

    def uplink_begin(self, conf: Conf, uplink_if: str, keys: tuple[UnitEnvLine, ...], wait: int) -> Script:
        """Начало укладывается в класс операции целиком: ожидание замка (не дольше
        `WAIT_MAX`), правка строк юнита и скрипт делят один бюджет `BEGIN_S` —
        иначе ответ не успел бы уйти, агент счёл бы начало отказом по сроку, а
        core довёл бы его до конца: новый аплинк стоял бы без итога транзакции."""
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})   # до замка и до ключей в юните
        text = render(conf)                           # форма — до замка: отказ формы ничего не трогает
        deadline = time.monotonic() + BEGIN_S
        self._lock.hold(min(float(wait), WAIT_MAX))
        try:
            if keys:
                self._units.env_put(GW_UNIT, keys)    # под замком: прогон юнита не перепишет их старыми
            env = self._env()
            env["UPLINK_IF"] = uplink_if
            env["AWG_GW_LOCK_HELD"] = "1"
            left = deadline - time.monotonic()
            if left < SCRIPT_MIN_S:
                # скрипт не запускался, транзакции нет: замок отпускаем здесь, итог агента пойдёт под коротким
                self._lock.release()
                return Script(False, "", "начало транзакции аплинка: срок вышел до запуска скрипта")
            with self._text_file("uplink", text) as path:
                got = self._run(["--uplink", path], env, min(UPLINK_S, left))
            self._uplink = uplink_if
            return got
        except BaseException:
            self._lock.release()
            raise

    def uplink_end(self, uplink_if: str, commit: bool) -> Script:
        """Конец транзакции. Начатой транзакции нет (агент или core перезапускались
        посреди неё) — шаг идёт под коротким замком: откат по журналу агента
        возвращает прежний конфиг и без начала."""
        env = self._env()
        env["UPLINK_IF"] = uplink_if
        env["AWG_GW_LOCK_HELD"] = "1"
        args = ["--uplink-commit" if commit else "--uplink-revert"]
        if self._uplink is None or not self._lock.held:
            with self._lock.brief(RECOVER_WAIT_S):
                return self._run(args, env, UPLINK_S)
        try:
            return self._run(args, env, UPLINK_S)
        finally:
            self._uplink = None
            self._lock.release()

    def join(self, conf: Conf, channel_port: int | None) -> Script:
        env = self._join_env(channel_port)
        with self._conf_file("link", conf) as path:
            return self._run(["--join", path], env, JOIN_S)

    def join_finish(self, channel_port: int | None, extra: tuple[EnvLine, ...]) -> Script:
        env = self._join_env(channel_port)
        env.update(_extra(extra))
        env["JOIN_FINISH"] = "1"                      # карантин снимает только этот прогон
        return self._run(["--apply", f"{self._conf_dir}/{self._link_if}.conf"], env, JOIN_S)

    # ── линк к резерву ───────────────────────────────────────────────────────
    def rsv_up(self, conf: Conf, admin_ips: tuple[str, ...]) -> Script:
        if conf.kind != "rsvlink":
            raise invalid("conf.kind", "shape")
        env = {"ADMIN_IPS": ",".join(admin_ips)}
        with self._conf_file("rsvlink", conf) as path:
            return self._run_script(RSV_SCRIPT, ["--up", path], env, RSV_S)

    def rsv(self, mode: str, arg: str) -> Script:
        args: list[str]
        if mode == "open":
            if not arg or _RSV_SOURCES.fullmatch(arg) is None:
                raise invalid("arg", "shape")
            args = ["--open", arg]
        elif mode == "tg":
            if arg not in ("on", "off"):
                raise invalid("arg", "shape")
            args = ["--tg", arg]
        else:
            if arg:
                raise invalid("arg", "shape")
            args = [f"--{mode}"]
        return self._run_script(RSV_SCRIPT, args, {}, RSV_S)

    def rsv_transfer(self) -> Transfer:
        done = self._host.run(["awg", "show", RSV_IF, "transfer"], timeout=READ_S, ok=range(256))
        if done.code != 0:
            return Transfer(False, 0, 0)
        rx = tx = 0
        for line in done.out.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
                rx += int(parts[1])
                tx += int(parts[2])
        return Transfer(True, rx, tx)

    # ── окружение и файлы ────────────────────────────────────────────────────
    def _env(self) -> dict[str, str]:
        env: dict[str, str] = {}
        try:
            lines = {ln.key: ln.value for ln in self._units.env(GW_UNIT)}
        except ApiError:
            lines = {}
        for key in UNIT_KEYS:
            val = lines.get(key, "")
            if val:
                env[key] = val
        env["LINK_IF"] = env.get("LINK_IF") or self._link_if
        env.setdefault("HOST_CONF_DIR", self._conf_dir)
        return env

    def _join_env(self, channel_port: int | None) -> dict[str, str]:
        env = {"LINK_IF": self._link_if, "HOST_CONF_DIR": self._conf_dir}
        if channel_port:
            env["LINK_CHANNEL_PORT"] = str(int(channel_port))
        return env

    def _conf_file(self, kind: str, conf: Conf) -> "_Tmp":
        return self._text_file(kind, render(conf))

    def _text_file(self, kind: str, text: str) -> "_Tmp":
        self._host.mkdir(str(self._tmp), mode=0o700)
        path = f"{self._tmp}/{kind}-{os.getpid()}.conf"
        self._host.write(path, text.encode("utf-8"), mode=0o600)
        return _Tmp(self._host, path)

    def _run(self, args: list[str], env: Mapping[str, str], timeout: float) -> Script:
        return self._run_script(SCRIPT, args, env, timeout)

    def _run_script(self, script: str, args: list[str], env: Mapping[str, str], timeout: float) -> Script:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        try:
            done = self._host.run([self._scripts + script, *args], timeout=timeout, env=env, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                return Script(False, "", f"скрипт {script} не отработал за {int(timeout)} с")
            raise
        out = (done.out + done.err).strip()
        m = None
        for m in HOW_RE.finditer(out):
            pass
        how = m.group(2).strip()[:64] if m else ""
        return Script(done.code == 0, how, out[-OUT_MAX:])


class _Tmp:
    def __init__(self, host: Host, path: str) -> None:
        self._host, self.path = host, path

    def __enter__(self) -> str:
        return self.path

    def __exit__(self, *exc: object) -> None:
        try:
            self._host.remove(self.path)
        except (ApiError, OSError):
            pass


def _extra(lines: tuple[EnvLine, ...]) -> dict[str, str]:
    out: dict[str, str] = {}
    for ln in lines:
        if ln.key not in EXTRA_KEYS:
            raise invalid(f"extra.{ln.key[:16]}", "unknown")
        if _ENV_VALUE.fullmatch(ln.value) is None:
            raise invalid(f"extra.{ln.key}", "shape")
        out[ln.key] = ln.value
    return out
