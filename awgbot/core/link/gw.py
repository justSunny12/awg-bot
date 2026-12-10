"""gw.py — сторона шлюза: скрипт обвязки `routing-gw-setup.sh` под службой хоста.

Дела агента: конфиг линка (`--link-apply`), транзакция аплинка (`--uplink`, затем
`--uplink-commit` или `--uplink-revert` под одним замком), сопряжение (`--join`, затем полная
обвязка `--apply` заданием) и полная обвязка заново (перезапуск юнита обвязки). Конфиг
приходит строками по белому списку (`allow.py`): служба хоста собирает текст сама, кладёт во
временный файл своего каталога состояния (0600) и отдаёт скрипту путём; текст с канала до неё
не доходит. Окружение скрипта — из строк юнита обвязки, которые служба хоста читает сама
(скрипт обычно получает его от юнита; к этому моменту строки уже переписаны под документ, и
проверки скрипта сверяют ровно то, с чем стартует обвязка), сверх них — что назвал агент
(`extra`: у свежего шлюза юнита ещё нет).

Замок обвязки (`os/applylock.py`) — тот же flock, что берёт скрипт на свой прогон: служба
хоста держит его сама и зовёт скрипт с `AWG_GW_LOCK_HELD=1`. Ожидание замка и скрипт делят
бюджет операции — скрипт сам замка не ждёт, и служба хоста не снимает его посреди ожидания
чужого прогона. Под замком транзакции аплинка идут только её шаги (и короткая правка строк
юнита); прочие прогоны скрипта — конфиг линка, сопряжение, полная обвязка после него — берут
свой flock и при идущей транзакции ждут её итога, как прежде ждал сам скрипт: иначе линк
переподнялся бы посреди пробы аплинка.
"""
from __future__ import annotations

import ipaddress
import itertools
import logging
import os
import threading
import time
from typing import Callable, Final, Mapping, cast

from awgbot.common import timeouts
from awgbot.core.job.model import Started
from awgbot.core.link import _script as S
from awgbot.core.link import allow
from awgbot.core.link._res import CONF_IN, GW_ETC, GW_SCRIPT, GW_STATUS, GW_UNIT, LINK_IF
from awgbot.core.link.gw_env import PATH as UNIT_PATH
from awgbot.core.link.gw_env import GwEnvFile, env_for_script
from awgbot.core.link.model import (JOIN_FINISH_S, UPLINK_WAIT_MAX, Conf, ConfKind, GwApplyHow, GwEnv, GwEnvKey,
                                    GwJoinHow, GwLinkHow, GwUplinkBeginHow, GwUplinkEndHow, UplinkKeys)
from awgbot.core.model import Ran, Why
from awgbot.core.os import scriptout
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.os.host import Done, Host, run_unit, tail, write_failed
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.core.route.model import KERNEL_TABLES
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Net4, Port

log = logging.getLogger("awgbot.core")

BEGIN_S: Final = timeouts.LOCAL_SCRIPT - 5.0           # бюджет операции со скриптом целиком: замок, юнит, скрипт
RECOVER_WAIT_S: Final = 5.0                            # конец транзакции без её начала ждёт замок не дольше
# Скрипту постановки линка и аплинка нужны бывают минуты (down/up линка до 3, stop/start юнита аплинка до 4), но
# вызов не длиннее класса «скрипт»: прогон дольше вызова агент принял бы за отказ, а служба хоста довела бы его без
# итога. Поэтому скрипту — весь бюджет операции, что остался после ожидания замка, а не его часть: снятый раньше
# срока прогон оставляет интерфейс на полпути.
LINK_S: Final = BEGIN_S                                # --link-apply: syncconf или down/up — в остатке бюджета
UPLINK_S: Final = BEGIN_S                              # --uplink: stop/start юнита аплинка — в остатке бюджета
UPLINK_END_S: Final = timeouts.LOCAL_SCRIPT * 3 / 4    # --uplink-commit/--uplink-revert — до 90 с: после скрипта
                                                       # ещё короткий замок и прежние ключи в юнит (daemon-reload),
                                                       # запаса в классе операции на большее нет
JOIN_S: Final = timeouts.LOCAL_SCRIPT * 3 / 4
RESTART_S: Final = timeouts.LOCAL_SCRIPT * 3 / 4       # перезапуск юнита обвязки — до 90 с, меньше класса операции;
                                                       # дольше юнит агент ждёт сам, опросом его состояния
LOCK_WAIT_S: Final = 45.0                              # конфиг линка и сопряжение ждут замок обвязки столько: скрипту
                                                       # остаётся не меньше 70 с бюджета; не дождались — `busy`
JOIN_LOCK_WAIT_S: Final = 300.0                        # задание ждёт замок, как прежде ждал сам скрипт
SCRIPT_MIN_S: Final = 10.0                             # меньше этого скрипту не оставляем — отказ без запуска
_LINK_HOWS: Final[tuple[GwLinkHow, ...]] = ("unchanged", "syncconf", "restarted")
_BEGIN_HOWS: Final[tuple[GwUplinkBeginHow, ...]] = ("unchanged", "installed")
_END_HOWS: Final[tuple[GwUplinkEndHow, ...]] = ("committed", "reverted", "unchanged")
_JOIN_HOWS: Final[Mapping[str, GwJoinHow]] = {"linked": "linked"}


def render(conf: Conf, kind: ConfKind) -> str:
    """Текст конфига по строкам. Вид не тот, что у шага (`kind`), — `invalid{why: shape}`: белый
    список берётся по виду, и конфиг аплинка с `Table = off`, поданный линком, прошёл бы его;
    не по белому списку — `invalid{why: whitelist}` (место — в журнал)."""
    if conf.kind != kind:
        raise invalid("conf.kind", "shape")
    try:
        allow.check(conf)
    except ValueError as e:
        log.info("конфиг %s не по белому списку: %s", conf.kind, e)
        raise invalid("conf", "whitelist") from None
    return allow.render(conf)


class GwLink:
    def __init__(self, host: Host, env: GwEnvFile, lock: ApplyLock, jobs: Jobs, *, scripts: str | None, state: str,
                 conf_dir: str, clock: Callable[[], float] = time.monotonic, scale: float = 1.0) -> None:
        """`scripts` — каталог скрипта обвязки (с косой чертой на конце); нет — операции
        отказывают `unavailable`. `state` — каталог состояния службы хоста: временные файлы
        конфигов — в его `link/`. `scale` — множитель своих ожиданий (замок, бюджет)."""
        self._host: Final = host
        self._env: Final = env
        self._lock: Final = lock
        self._jobs: Final = jobs
        self._scripts: Final = scripts
        self._tmp: Final = f"{state.rstrip('/')}/link"
        self._conf_dir: Final = conf_dir.rstrip("/")
        self._clock: Final = clock
        self._scale: Final = scale
        # Состояние транзакции аплинка — явное, под `_guard`: «нет», «начало идёт» (замок берётся,
        # юнит и скрипт `--uplink` в работе), «начата» (замок у службы хоста до итога), «итог идёт».
        # Итог при идущем начале — `busy{why: ours}`: перезапустившийся агент не запустит откат
        # параллельно с `--uplink`; «начата» при отпущенном по сроку замке — прежняя, не наша.
        self._guard: Final = threading.Lock()
        self._phase = "none"
        self._seq: Final = itertools.count(1)

    # ── линк ────────────────────────────────────────────────────────────────
    def link_apply(self, conf: Conf, iface_nets: tuple[Net4, ...], extra: GwEnv | None) -> Ran[GwLinkHow]:
        text = render(conf, "link")
        env = self._script_env(extra)
        env["IFACE_NETS"] = " ".join(str(n) for n in iface_nets)
        if not self._host.exists(UNIT_PATH) and _token_only(conf):
            env["LINK_CHECK_KIND"] = "join"               # шлюз в сопряжении возвращается на конфиг по токену
        done = self._locked(lambda left: self._with_text("link", text, ["--link-apply"], env, min(LINK_S, left)))
        return S.outcome(done, "link", _LINK_HOWS, where=GW_SCRIPT)

    # ── транзакция аплинка ──────────────────────────────────────────────────
    def uplink_begin(self, conf: Conf, uplink_if: str, keys: UplinkKeys, wait: int) -> Ran[GwUplinkBeginHow]:
        """Начало укладывается в класс операции целиком: ожидание замка (не дольше
        `UPLINK_WAIT_MAX`), правка строк юнита и скрипт делят один бюджет `BEGIN_S` — иначе
        ответ не успел бы уйти, агент счёл бы начало отказом по сроку, а служба хоста довела бы
        его до конца: новый аплинк стоял бы без итога транзакции. Отказ после взятого замка —
        исход для агента неизвестный: ключи могли лечь в юнит, скрипт — начать; замок отпущен,
        откат по журналу агента идёт под коротким."""
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})   # до замка и до ключей в юните
        text = render(conf, "uplink")                 # форма — до замка: отказ формы ничего не трогает
        # строку юнита правит только `gw_env_put` под замком обвязки — окно до замка ничтожно
        _not_link(uplink_if, self._unit_link())
        deadline = self._clock() + BEGIN_S * self._scale
        with self._guard:
            if self._phase in ("beginning", "ending") or (self._phase == "begun" and self._lock.held):
                raise ApiError("busy", {"why": "ours"})
            self._phase = "beginning"
        try:
            self._lock.hold(min(float(wait), float(UPLINK_WAIT_MAX)) * self._scale)
        except BaseException:
            self._set_phase("none")
            raise
        try:
            self._drop_stale_before(uplink_if)
            unit = self._keys_put(keys)               # под замком: прогон юнита не перепишет их старыми
            env = self._script_env(None, unit)
            env["UPLINK_IF"] = uplink_if
            left = deadline - self._clock()
            if left < SCRIPT_MIN_S * self._scale:
                # скрипт не запускался: замок отпускаем здесь, откат строк юнита агент сделает под коротким
                self._lock.release()
                self._set_phase("none")
                return scriptout.timed_out()
            done = self._with_text("uplink", text, ["--uplink"], env, min(UPLINK_S, left / self._scale))
            self._set_phase("begun")
            return S.outcome(done, "uplink", _BEGIN_HOWS, where=GW_SCRIPT)
        except BaseException:
            self._lock.release()
            self._set_phase("none")
            raise

    def _unit_link(self) -> str | None:
        """Имя линка из юнита для сверки до замка. Юнит не прочитан — `None`: сверка только с
        именем по умолчанию, а отказ чтения выходит под замком, после уборки давней копии
        аплинка. Отказ здесь, до уборки, агент счёл бы исходом неизвестным и пошёл бы в откат —
        `--uplink-revert` поставил бы давнюю копию поверх стоящего конфига."""
        try:
            return self._env.get().link_if
        except ApiError:
            return None

    def _drop_stale_before(self, uplink_if: str) -> None:
        """Копия прежнего конфига аплинка (`<аплинк>.conf.before`) от прежней транзакции — её итог её не убрал
        (`--uplink-commit` не дошёл, `--uplink-revert` не вернул) — прочь до ключей и скрипта. Иначе отказ
        `--uplink` до его собственной уборки копии (проверка конфига не прошла) или обрыв между началом и
        скриптом ведут агента к откату, и `--uplink-revert` ставит эту давнюю копию поверх стоящего конфига.
        Своя копия транзакции появляется только после скрипта этого начала; журнал агента к началу уже
        разобран (откат прерванной идёт до новой транзакции под теми же замками). Стоящего конфига нет —
        копия единственная, не трогаем."""
        conf = f"{self._conf_dir}/{uplink_if}.conf"
        before = f"{conf}.before"
        try:
            if not (self._host.exists(before) and self._host.exists(conf)):
                return
            self._host.remove(before)
        except OSError as e:
            log.warning("копия прежнего аплинка %s не убрана перед транзакцией: %s", before, e)
            return
        log.warning("копия прежнего аплинка %s от прежней транзакции убрана перед новой", before)

    def uplink_end(self, uplink_if: str, commit: bool, restore: UplinkKeys | None) -> Ran[GwUplinkEndHow]:
        """Конец транзакции. `restore` — прежние ключи признания: при откате они возвращаются
        здесь же, под тем же замком, что и прежний конфиг, — иначе ждущий прогон юнита успел бы
        поднять обвязку с новыми ключами поверх старого конфига. Начатой транзакции нет (агент
        или служба хоста перезапускались посреди неё) — шаг идёт под коротким замком: откат по
        журналу агента возвращает прежнее и без начала. Начало ещё идёт — `busy{why: ours}`.

        Окружение скрипта из юнита здесь не берётся: режимам итога нужны только имя аплинка и
        каталог конфигов, а отказ чтения при начатой транзакции вышел бы до скрипта — откат не
        вернул бы прежний конфиг. Прежние ключи `restore` пишутся в юнит после скрипта; их отказ —
        `refused{why: unit_restore}`, замок отпущен.

        Имя линка сверяется после взятой фазы: при начатой транзакции отказ отпускает замок
        (иначе прочие прогоны обвязки получали бы `busy` до предельного срока удержания)."""
        env = {"UPLINK_IF": uplink_if, "HOST_CONF_DIR": self._conf_dir, "AWG_GW_LOCK_HELD": "1"}
        args = ["--uplink-commit" if commit else "--uplink-revert"]
        back = None if commit else restore
        with self._guard:
            if self._phase in ("beginning", "ending"):
                raise ApiError("busy", {"why": "ours"})
            ours = self._phase == "begun" and self._lock.held
            self._phase = "ending"
        try:
            if ours:
                try:
                    _not_link(uplink_if, None)        # начало это имя отвергло — сюда оно не доходит
                    return self._end(args, env, back)
                finally:
                    self._lock.release()
            _not_link(uplink_if, None)
            with self._lock.brief(RECOVER_WAIT_S * self._scale):
                return self._end(args, env, back)
        finally:
            self._set_phase("none")

    def _end(self, args: list[str], env: Mapping[str, str], restore: UplinkKeys | None) -> Ran[GwUplinkEndHow]:
        got = S.outcome(self._run(args, env, UPLINK_END_S), "uplink", _END_HOWS, where=GW_SCRIPT)
        if restore is None:
            return got
        try:
            self._keys_put(restore)                   # вложенный brief этого потока замок второй раз не берёт
        except ApiError as e:
            if e.name == "busy":
                # замок правки занят соседней правкой: строки не тронуты, итог повторяем целиком
                # (агент на `busy` журнал не убирает), а не «откат не удался»
                raise
            log.warning("строки юнита обвязки после отката аплинка не возвращены: %s", e.name)
            return scriptout.refused("unit_restore", text=got.text) if got.end == "ok" else got
        return got

    def _keys_put(self, keys: UplinkKeys) -> GwEnv:
        """Ключи признания — в юнит (`None` — строку снять); ответ — параметры записанного юнита.
        Юнита ещё нет и ставить нечего — пустые параметры, как у чтения юнита, которого нет."""
        if keys.pub is None and keys.prev_pub is None and not self._host.exists(UNIT_PATH):
            return GwEnv()
        drop: list[GwEnvKey] = []
        if keys.pub is None:
            drop.append("gateway_pubkey")
        if keys.prev_pub is None:
            drop.append("gateway_prev_pubkey")
        return self._env.put(GwEnv(gateway_pubkey=keys.pub, gateway_prev_pubkey=keys.prev_pub), tuple(drop))[1]

    def _set_phase(self, phase: str) -> None:
        with self._guard:
            self._phase = phase

    # ── сопряжение и полная обвязка ─────────────────────────────────────────
    def join(self, conf: Conf, channel_port: Port | None) -> Ran[GwJoinHow]:
        text = render(conf, "link")
        env = self._join_env(channel_port)
        done = self._locked(lambda left: self._with_text("link", text, ["--join"], env, min(JOIN_S, left)))
        return S.outcome(done, "join", _JOIN_HOWS, where=GW_SCRIPT)

    def join_finish(self, channel_port: Port | None, extra: GwEnv) -> Started:
        """Полный прогон обвязки после сопряжения — заданием: на свежем хосте он ставит пакеты
        и идёт минуты, в класс операции не укладывается. Итог — чтением `job.wait`.

        Из юнита — только строки о самом шлюзе (ключи признания аплинка, метка и таблица аплинка),
        поверх — имя линка и порт канала сопряжения и что назвал агент. Повторно сопрягаемый шлюз уже
        помечен: без ключей признания скрипт счёл бы его непомеченным — ни статуса признанного, ни
        политики «метка → аплинк» шагом обвязки, ни VPN-транзита, и юнит переписался бы без строк
        аплинка, а первый аплинк документом, который вернул бы их свежему шлюзу, тут не меняется
        (маскарад и MSS туннеля со строками политики обвязки стоят и так). Строки, которые
        доставляет сервер (доступы, VPN-транзит, подсети), из юнита не берутся: сопряжение может
        быть уже с другим сервером, и до его документа действовали бы доступы и транзит прежнего. Строки читаются под замком: идущая
        транзакция аплинка пишет ключи признания в юнит (откат — прежние), и прогон, ждавший её
        итога, берёт то, что она оставила. Юнит не прочитан — исход задания, скрипт не запускается."""
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        _table_clear(extra)
        over = self._join_env(channel_port)
        over.update(env_for_script(extra))
        over["JOIN_FINISH"] = "1"                     # карантин снимает только этот прогон
        over["AWG_GW_LOCK_HELD"] = "1"
        args = ["--apply", f"{self._conf_dir}/{over.get('LINK_IF') or LINK_IF}.conf"]

        def work() -> Outcome[None]:
            with self._lock.alone(JOIN_LOCK_WAIT_S * self._scale):     # идёт транзакция аплинка — ждём итога
                if self._on_token(args[1]):
                    return Outcome(scriptout.refused("pairing"))
                env = {**self._script_env(None, _own(self._env.get())), **over}
                how: GwApplyHow = "done"
                return Outcome(S.plain(self._run(args, env, float(JOIN_FINISH_S - JOIN_LOCK_WAIT_S)), how,
                                       where=GW_SCRIPT))
        return Started(self._jobs.start("gwjoin", work))

    def _on_token(self, path: str) -> bool:
        """Линк под замком обвязки — снова на ключах токена: между чтением агента и этим прогоном пришла новая
        команда подключения и поставила линк по токену с карантином. Полная обвязка `JOIN_FINISH=1` сняла бы
        карантин с линка, которому ещё не введён код, — при любом порядке зовущих она не начинается. Конфиг не
        прочитан или не разобран — решает скрипт, как прежде: он сам читает тот же файл и откажет без него."""
        try:
            text = self._host.read(path).decode("utf-8", "replace")
            return _token_only(allow.lines_of(text, "link"))
        except (OSError, ApiError, ValueError):
            return False

    def reassert(self) -> Ran[GwApplyHow]:
        """Перезапуск юнита обвязки: он зовёт скрипт с окружением своих строк. Срок вышел, а юнит
        ещё работает — отказ `timeout{why: unit}`: откатывать поверх нельзя. Причина названа, чтобы
        агент отличал этот срез (задание systemd идёт) от срока своего вызова и обрыва."""
        done = run_unit(self._host, ["systemctl", "restart", GW_UNIT], timeout=RESTART_S)
        how: GwApplyHow = "done"
        if done.code == 0:
            return scriptout.ok(how, text=done.out)
        return scriptout.refused(self._lan_fail(), text=tail(done.err or done.out))

    def _lan_fail(self) -> Why:
        """Причина отказа юнита обвязки — код локальной сети из файла итога; нет его — `unknown`
        (строк скрипта юнит не отдаёт)."""
        try:
            text = self._host.read(GW_STATUS).decode("utf-8", "replace")
        except OSError:
            return "unknown"
        for line in text.splitlines():
            if line.startswith("LAN_ERROR="):
                code = line[10:].strip()
                return cast(Why, code) if code in scriptout.WHYS else "unknown"
        return "unknown"

    # ── уборка ──────────────────────────────────────────────────────────────
    def sweep(self) -> None:
        """После открытия сокета: копии конфигов, которые скрипт обвязки берёт из аргумента
        (`.conf-in.*`, с ключами), остаются после снятого по сроку прогона — прочь, если чужой
        прогон (юнит) сейчас не идёт. Свои временные конфиги прежнего процесса убирает старт
        службы хоста до открытия сокета (`link/` — каталог одних копий на вызов)."""
        try:
            left = any(name.startswith(CONF_IN) for name in self._host.names(GW_ETC))
        except (ApiError, OSError):
            return
        if not left:
            return                                     # убирать нечего: замок обвязки не берётся (у сервера его нет)
        try:
            with self._lock.brief(0):
                self._sweep_dir(GW_ETC, lambda name: name.startswith(CONF_IN))
        except ApiError:
            pass

    def _sweep_dir(self, folder: str, match: Callable[[str], bool]) -> None:
        try:
            names = self._host.names(folder)
        except (ApiError, OSError):
            return                                     # каталог не прочитан: уборка — не повод не подняться
        for name in names:
            if match(name):
                try:
                    self._host.remove(f"{folder}/{name}")
                except OSError:
                    pass

    # ── окружение, файлы, прогон ────────────────────────────────────────────
    def _script_env(self, extra: GwEnv | None, unit: GwEnv | None = None) -> dict[str, str]:
        """Окружение скрипта: строки юнита, сверх них — `extra`. Юнит не прочитан — отказ
        `failed{why: read}` (как у чтения `gw_env`): с пустыми строками скрипт пошёл бы с
        умолчаниями и сверял конфиг не с тем, с чем стартует обвязка. Юнита нет — пусто.
        `unit` — параметры юнита, только что записанного под тем же замком: не перечитываются."""
        if unit is None:
            unit = self._env.get()
        env = env_for_script(unit)
        env.setdefault("LINK_IF", LINK_IF)
        env["HOST_CONF_DIR"] = self._conf_dir
        if extra is not None:
            env.update(env_for_script(extra))
        return env

    def _join_env(self, channel_port: Port | None) -> dict[str, str]:
        env = {"LINK_IF": LINK_IF, "HOST_CONF_DIR": self._conf_dir}
        if channel_port:
            env["LINK_CHANNEL_PORT"] = str(int(channel_port))
        return env

    def _locked(self, run: Callable[[float], Done | None]) -> Done | None:
        """Прогон под своим замком обвязки (не под замком транзакции аплинка: идёт она — ждём её
        итога); не дождались замка — `busy{why: script}`."""
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        deadline = self._clock() + BEGIN_S * self._scale
        with self._lock.alone(LOCK_WAIT_S * self._scale):
            left = deadline - self._clock()
            if left < SCRIPT_MIN_S * self._scale:
                raise ApiError("busy", {"why": "script", "seconds": int(LOCK_WAIT_S)})
            return run(left / self._scale)

    def _with_text(self, kind: str, text: str, mode: list[str], env: Mapping[str, str], timeout: float) -> Done | None:
        """Конфиг — во временный файл (имя на вызов: два вызова одного вида не подменят и не
        удалят файл друг друга), путь — скрипту. Файл не записан (места нет) — `failed{write}`:
        по договору это «скрипт не запускался», а голая ошибка ОС ушла бы внутренним отказом —
        для агента исходом неизвестным."""
        try:
            self._host.mkdir(self._tmp, mode=0o700)
        except OSError as e:
            raise write_failed(self._tmp, e) from None
        path = f"{self._tmp}/{kind}-{os.getpid()}-{next(self._seq)}.conf"
        try:
            try:
                self._host.write(path, text.encode("utf-8"), mode=0o600)
            except OSError as e:
                raise write_failed(path, e) from None
            return self._run([*mode, path], {**env, "AWG_GW_LOCK_HELD": "1"}, timeout)
        finally:
            try:
                self._host.remove(path)
            except OSError:
                pass

    def _run(self, args: list[str], env: Mapping[str, str], timeout: float) -> Done | None:
        return S.run(self._host, self._scripts, GW_SCRIPT, args, env, timeout=timeout)


def _table_clear(extra: GwEnv) -> None:
    """Таблица аплинка, которую агент называет полной обвязке сопряжения, — не служебная таблица
    ядра: обвязка запишет её в юнит и поставит в неё маршрут по умолчанию в аплинк и правило по
    метке, а в таблице 254 это весь трафик хоста. Конфиг линка (`--link-apply`) таблицы не
    берёт — там проверки нет; правка строк юнита сверяет её сама (`gw_env.py`)."""
    if extra.uplink_table in KERNEL_TABLES:
        raise invalid("uplink_table", "range")


def _own(unit: GwEnv) -> GwEnv:
    """Строки юнита о самом шлюзе — для полной обвязки сопряжения: ключи признания аплинка (по ним
    скрипт находит свой аплинк) и метка с таблицей аплинка (их ставят на хосте, сервер их не
    доставляет). Прочее — от сервера: подсети, доступы, транзит, порт канала; имя линка сопряжение
    ставит своё."""
    return GwEnv(gateway_pubkey=unit.gateway_pubkey, gateway_prev_pubkey=unit.gateway_prev_pubkey,
                 tg_mark=unit.tg_mark, uplink_table=unit.uplink_table)


def _not_link(uplink_if: str, unit_link: str | None) -> None:
    """Аплинк — не линк: конфиг аплинка ложится в `<каталог>/<аплинк>.conf`, и при имени линка
    транзакция переписала бы (или откатом вернула бы) конфиг линка."""
    if uplink_if == LINK_IF or (unit_link is not None and uplink_if == unit_link):
        raise invalid("uplink_if", "link")


def _token_only(conf: Conf) -> bool:
    """Конфиг по токену подключения: `AllowedIPs` пира — только /30 самого линка."""
    addr = next((ln.value for ln in conf.lines if ln.section == "Interface" and ln.key == "Address"), "")
    allowed = next((ln.value for ln in conf.lines if ln.section == "Peer" and ln.key == "AllowedIPs"), "")
    try:
        link = str(ipaddress.ip_interface(addr.split(",")[0].strip()).network)
    except ValueError:
        return False
    entries = [e.strip() for e in allowed.split(",") if e.strip()]
    return bool(entries) and all(e == link for e in entries)


__all__ = ["render", "GwLink"]
