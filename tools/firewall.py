"""
tools/firewall.py — `awg-bot firewall …`: файервол хоста в одной точке.

  status                     что включено, что живёт в ядре, есть ли расхождения
  setup                      мастер: вайтлист SSH, прочие порты, проверка входа
                             (фильтр ставится на пробу), потом `confirm`
  confirm [--disable-ufw]    вход проверен: фильтр включён насовсем (и ufw
                             снят, если просили)
  apply                      пересобрать таблицу из conf (после правки руками)
  allow <ip|cidr|имя> …      добавить в вайтлист SSH и применить
  deny  <ip|cidr|имя> …      убрать из вайтлиста: при включённом фильтре —
                             проверкой входа, потом `confirm`
  off                        снять фильтр, enabled: false (SSH откроется всем)
  rollback                   откатить идущую проверку входа сейчас

Проверка входа — страховка от самозапирания. `setup` и `deny` не включают
фильтр и не пишут новый список в настройки сразу: таблица с ними ставится на
пробу — только в ядро и только на срок (срок держит служба хоста). Вход новым
подключением прошёл — `confirm` записывает настройки, и таблица становится
принятой. Не прошёл или `confirm` не прозвучал — по сроку возвращается прежнее,
в настройках ничего не менялось, так что сверка не вернёт фильтр следующим
тактом. Пока проверка идёт, в чате администратора висит её сообщение с
кнопками «Подтвердить», «Откатить сейчас» и «Скрыть»: кнопки делают то же, что
`confirm` и `rollback`, кто первым подтвердил или откатил — того итог. Любой
исход приходит новым сообщением со звуком (итог по сроку — сразу к сроку), а
сообщение о начале проверки при этом убирается.
"""
from __future__ import annotations

# Команда ходит к модулю файервола агента по его сокету (`firewall_trial.Link`): базу и
# настройки не открывает, таблицу не ставит, в Telegram не пишет — сообщения о проверке
# входа шлёт процесс службы. Всё, что команда печатает и на чём решает, что спрашивать
# (список входа, «фильтр включён», прочие порты, устройства администратора), — из ответов
# агента; прочие порты мастер пишет его операцией. Агент не слушает — отказ; мимо сокета
# идёт только аварийный `off` (`firewall_lever`).

import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime

from awgbot.agent.firewall.model import ABSENT, LAST_ADDRESS, TRIAL_GONE, TRIAL_RUNNING, FwState, Preview, TrialEnd
from awgbot.common import config
from awgbot.common.nets import classify
from awgbot.proto.errors import RemoteError
from tools import agentcli, firewall_trial as trial
from tools.firewall_trial import Fail, Link, refused

RECENT = 3600            # с: `confirm` в этот срок после конца неподтверждённой проверки — о ней, а не «просто так»

CONFIRMED, ROLLED, EXPIRED, NONE = "confirmed", "rolled", "expired", "none"
_BUSY = ("[ОШИБКА] проверка входа уже идёт: awg-bot firewall confirm — подтвердить, "
         "awg-bot firewall rollback — откатить")
_LAST = ("[ОШИБКА] это последний адрес: без адресов фильтр открывает вход со всех адресов. "
         "Выключить фильтр целиком — awg-bot firewall off")


def _parse_entries(raw: str) -> list[str]:
    out: list[str] = []
    for tok in raw.replace(",", " ").split():
        kind, val = classify(tok)                    # ValueError → наружу
        if val not in out:
            out.append(val)
    return out


def _tty_input(prompt: str) -> str:
    """Ответ — из терминала, а не из stdin: установщик зовёт этот модуль из
    трубы (`curl … | sudo bash`), где stdin занят текстом скрипта. Обычный
    input() ловил там EOF, молча возвращал «нет», и «поставить nftables?»
    отвечало отказом за человека, сказавшего «да»."""
    try:
        with open("/dev/tty", "r+", encoding="utf-8") as tty:
            tty.write(prompt)
            tty.flush()
            return tty.readline().rstrip("\n")
    except OSError:
        return input(prompt)


def _ask(prompt: str, default: str = "") -> str:
    try:
        v = _tty_input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    except EOFError:
        v = ""
    return v or default


def _yes(prompt: str) -> bool:
    return _ask(f"{prompt} [y/N]").lower() == "y"


@dataclass(frozen=True)
class _View:
    """Что стоит или встанет — строками вывода."""
    ssh_port: int
    allow4: list[str]
    allow6: list[str]
    unresolved: list[str]
    nets: list[str]
    admin: list[str]
    udp: list[int]
    open_tcp: list[int]
    open_udp: list[int]


def _view(st: FwState, pv: Preview | None = None) -> _View:
    """По состоянию у агента и тому, что встанет (`pv`); прочие порты — из настроек (`st`):
    мастер записывает их до предпросмотра."""
    if pv is None:
        return _View(ssh_port=int(st.ssh_port), allow4=list(st.allow4), allow6=list(st.allow6),
                     unresolved=list(st.unresolved), nets=list(st.tunnel_nets4), admin=list(st.admins),
                     udp=list(st.udp_ports), open_tcp=list(st.open_tcp), open_udp=list(st.open_udp))
    return _View(ssh_port=int(pv.ssh_port), allow4=list(pv.allow4), allow6=list(pv.allow6),
                 unresolved=list(pv.unresolved), nets=list(pv.tunnel_nets4), admin=list(pv.admin_addrs),
                 udp=list(pv.udp_ports), open_tcp=list(st.open_tcp), open_udp=list(st.open_udp))


def _print_spec(v: _View) -> None:
    print("  SSH из туннеля   : только устройствам админа")
    print(f"  порт SSH         : {v.ssh_port}")
    print(f"  вайтлист v4      : {', '.join(v.allow4) or '—'}")
    print(f"  вайтлист v6      : {', '.join(v.allow6) or '—'}")
    if v.unresolved:
        print(f"  НЕ резолвятся    : {', '.join(v.unresolved)}")
    print(f"  SSH открыт всем  : {'ДА' if not v.allow4 and not v.allow6 else 'нет'}")
    print(f"  подсети туннеля  : {', '.join(v.nets) or '—'}")
    print(f"  устройства админа: {', '.join(v.admin) or '—'}")
    print(f"  порты awg (udp)  : {', '.join(map(str, v.udp)) or 'НЕ НАЙДЕНЫ'}")
    print(f"  прочие tcp/udp   : {v.open_tcp or '—'} / {v.open_udp or '—'}")


def _flag(args: list[str], name: str) -> str | None:
    """Значение флага `--name X` или None. Пустая строка — флаг без значения."""
    for i, a in enumerate(args):
        if a == name:
            return args[i + 1] if i + 1 < len(args) else ""
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def _recent(done: TrialEnd) -> bool:
    """Неподтверждённая проверка кончилась только что: не прошло `RECENT` с её срока
    (снятая раньше срока — тем более)."""
    return time.time() - datetime.fromisoformat(done.until).timestamp() < RECENT


def _try(fw, allow: list[str], seconds: int) -> int:
    """Начать проверку входа: таблица с фильтром и вайтлистом `allow` — на пробу.
    Настройки не меняются до `confirm`; принятую таблицу, если её ещё нет, ставит агент."""
    try:
        got = fw.trial_start(allow, seconds, trial.who())
    except RemoteError as e:
        if refused(e, TRIAL_RUNNING):
            print(_BUSY)
            return 1
        raise
    trial.started(got)
    return 0


# ── команды ──────────────────────────────────────────────────────────────────

def cmd_status(_args, link: Link | None = None) -> int:
    st = (link or Link()).fw().state()
    print(f"firewall.enabled : {'да' if st.enabled else 'НЕТ (фильтр выключен, таблица держит только NAT)'}")
    print(f"таблица в ядре   : {'есть' if st.present else 'НЕТ'}")
    print(f"файл = желаемому : {'да' if st.in_file else 'НЕТ (apply пересоберёт)'}")
    if st.present and not st.trial_left_s:
        want = set(st.admins) if st.enabled else set()
        live = set(st.admins_live or ())
        mark = "совпадает" if want == live else f"РАСХОЖДЕНИЕ (ядро: {', '.join(sorted(live)) or '—'})"
        print(f"set устройств    : {mark}")
    left = int(st.trial_left_s)
    print(f"проверка входа   : {f'ИДЁТ, осталось {left} с — нужен confirm' if left else 'нет'}")
    print(f"ufw              : {'АКТИВЕН (второй владелец правил)' if st.ufw else 'выключен/нет'}")
    print("желаемое:")
    _print_spec(_view(st))
    return 0


def _ensure_nft() -> bool:
    """На чистом хосте nftables может не быть — предложить поставить, как
    делал прежний harden_firewall.sh. Без nft мастеру делать нечего."""
    import shutil
    if shutil.which("nft"):
        return True
    print("nft (пакет nftables) не найден — без него файервол не собрать.")
    if not shutil.which("apt-get") or not _yes("Установить nftables через apt сейчас?"):
        print("поставьте вручную: apt install nftables — и повторите setup")
        return False
    rc = subprocess.run(["apt-get", "install", "-y", "nftables"]).returncode
    if rc != 0 or not shutil.which("nft"):
        print("[ОШИБКА] nftables так и не появился")
        return False
    return True


def cmd_setup(_args, link: Link | None = None) -> int:
    """Мастер. Неинтерактивный вызов из установщика — `--allow "<список>" --yes`
    (пустой список означает осознанно открытый SSH), `--rollback-seconds N`
    задаёт время на проверку входа: при установке человек ещё занят и трёх
    минут ему мало. Установщик зовёт мастер сразу после запуска службы — агента
    мастер ждёт (`Link.ready`)."""
    link = link or Link()
    args = list(_args or [])
    allow_flag = _flag(args, "--allow")
    assume_yes = "--yes" in args
    try:
        rb_seconds = int(_flag(args, "--rollback-seconds") or trial.SECONDS)
    except ValueError:
        print("[ОШИБКА] --rollback-seconds: число секунд"); return 1
    print("═══ Файервол хоста: единственная точка — таблица awg_bot_guard ═══\n")
    if not _ensure_nft():
        return 1
    if allow_flag is not None:
        try:
            allow = _parse_entries(allow_flag)
        except ValueError as e:
            print(f"[ОШИБКА] {e}"); return 1
        fw = link.ready()
        pv = fw.preview(allow, True)
        _print_spec(_view(fw.state(), pv))
        if pv.unresolved:
            print(f"[!] не резолвятся: {', '.join(pv.unresolved)} — в таблицу не попадут")
        if not assume_yes and not _yes("Поставить на проверку входа?"):
            return 1
        return _try(fw, allow, rb_seconds)
    # список и прочие порты, которые мастер показывает и оставляет по Enter, — у агента: ждём его здесь
    fw = link.ready()
    now = fw.state()
    cur = list(now.allow)
    print("ВАШИ адреса для SSH (IP, CIDR или имя DynDNS; через запятую/пробел).")
    print("Из туннеля SSH открыт устройствам админа всегда — этот список про вход")
    print("СНАРУЖИ. Не сводите его к туннелю: упавший awg оставит без входа.")
    print(f"Сейчас: {', '.join(cur) or '— (SSH открыт всем)'}")
    raw = _ask("Вайтлист (Enter — оставить; '-' — очистить)")
    if raw == "-":
        allow: list[str] = []
    elif raw:
        try:
            allow = _parse_entries(raw)
        except ValueError as e:
            print(f"[ОШИБКА] {e}")
            return 1
    else:
        allow = list(cur)
    if not allow and not _yes("Вайтлист пуст: SSH останется ОТКРЫТ ДЛЯ ВСЕХ (только ключи). Так и оставить?"):
        return 1

    def ports(name: str, curp: list[int]) -> list[int]:
        raw = _ask(f"{name} — прочие порты хоста (Enter — {curp or '—'}; '-' — очистить)")
        if raw == "-":
            return []
        if not raw:
            return [int(p) for p in curp]
        try:
            return [int(p) for p in raw.replace(",", " ").split()]
        except ValueError:
            print("[ОШИБКА] порты — числа"); raise
    try:
        open_tcp = ports("open_tcp", list(now.open_tcp))
        open_udp = ports("open_udp", list(now.open_udp))
    except ValueError:
        return 1

    # прочие порты — в настройки сразу: запереть вход они не могут. Вайтлист и «фильтр включён» — только
    # после подтверждения входа.
    fw.open_ports_put(open_tcp, open_udp)

    st = fw.state()
    pv = fw.preview(allow, True)
    view = _view(st, pv)
    print("\nБудет поставлено на проверку входа:")
    _print_spec(view)
    print("\n" + pv.table)
    if pv.unresolved:
        print(f"[!] не резолвятся: {', '.join(pv.unresolved)} — в таблицу не попадут")
    if not view.udp:
        print("[!] ListenPort не найден ни в одном conf — входящий порт AWG НЕ будет открыт — пользователи не подключатся")
        if not _yes("Продолжить?"):
            return 1
    if st.ufw:
        print("[i] ufw активен: до `confirm --disable-ufw` он остаётся вторым слоем;")
        print("    пакет должен пройти оба — это временно и безопасно.")
    if not _yes("Поставить на проверку входа?"):
        return 1
    return _try(fw, allow, trial.SECONDS)


def cmd_confirm(args, link: Link | None = None) -> int:
    link = link or Link()
    fw = link.fw()
    st: FwState | None = None
    try:
        outcome = str(fw.confirm(0).outcome)
    except RemoteError as e:
        if not refused(e, TRIAL_GONE):
            raise
        outcome = NONE
    if outcome == CONFIRMED:
        print("✓ вход подтверждён: настройки записаны, фильтр включён насовсем")
    elif outcome == NONE:
        print("проверки входа нет — подтверждать нечего")
        done = fw.last()
        if done is not None and done.outcome != CONFIRMED and _recent(done):
            # проверка кончилась только что (срок, другое действие, откат) — человек подтверждает её
            print("[!] последняя проверка входа не подтверждена — изменения НЕ применены (итог — в чате). "
                  "Повтори команду заново")
            return 1
        st = fw.state()
        if not st.enabled:
            print("[!] фильтр не включён. Включить: awg-bot firewall setup")
            return 1
    elif outcome == EXPIRED:
        print("[!] срок проверки входа вышел — изменения НЕ применены, возвращено прежнее. Повтори команду заново")
    else:
        print("[!] проверку входа прервало другое действие (сменилась таблица файервола или список адресов) — "
              "изменения НЕ применены. Повтори команду заново")
    if outcome not in (CONFIRMED, NONE):
        return 1
    if (st or fw.state()).ufw:
        if "--disable-ufw" in args or _yes("ufw активен — выключить (таблица awg_bot_guard уже держит всё)?"):
            rc = subprocess.run(["ufw", "disable"], capture_output=True)
            print("✓ ufw выключен" if rc.returncode == 0 else
                  f"[!] ufw disable: {rc.stderr.decode(errors='replace').strip()}")
        else:
            print("[i] ufw оставлен — два владельца правил; выключить позже: ufw disable")
    return cmd_status(args, link)


def cmd_apply(_args, link: Link | None = None) -> int:
    fw = (link or Link()).fw()
    if not fw.state().enabled:
        print("firewall.enabled=false — сначала `awg-bot firewall setup`")
        return 1
    fw.sync()
    print(f"✓ таблица {trial.TABLE} применена, файл {trial.RULES_FILE}")
    return 0


def cmd_allow(args, link: Link | None = None) -> int:
    try:
        entries = _parse_entries(" ".join(args))
    except ValueError as e:
        print(f"[ОШИБКА] {e}"); return 1
    if not entries:
        print("укажите адреса"); return 1
    fw = (link or Link()).fw()
    st = fw.state()
    was, on = list(st.allow), st.enabled
    got = fw.allow_add(entries)                      # добавление запереть не может — без проверки входа
    print(f"вайтлист: {', '.join(was + [v for v in entries if v not in was])}")
    if not on:
        print("firewall.enabled=false — записано в conf, применится после `setup`")
    elif got.refused is not None:
        r = got.refused                              # список записан, таблицу доставит сверка
        raise Fail(trial.core_words(r.op, r.code, r.why, r.detail))
    else:
        print(f"✓ таблица {trial.TABLE} применена, файл {trial.RULES_FILE}")
    return 0


def cmd_deny(args, link: Link | None = None) -> int:
    link = link or Link()
    try:
        entries = _parse_entries(" ".join(args))
    except ValueError as e:
        print(f"[ОШИБКА] {e}"); return 1
    if not entries:
        print("укажите адреса"); return 1
    # список и «фильтр включён» — у агента. Ждём его, как перед проверкой входа: пока он не ответил,
    # не узнать, начнёт ли удаление проверку (при включённом фильтре) или правит список сразу
    fw = link.ready()
    st = fw.state()
    was, on = list(st.allow), st.enabled
    absent = [v for v in entries if v not in was]
    if absent:
        print(f"нет в вайтлисте: {', '.join(absent)}")
    cur = [v for v in was if v not in entries]
    if cur == was:
        return 1                             # убирать нечего — проверку входа не начинаем
    if not cur and on:
        # как и в чате: без адресов включённый фильтр открывает вход всем — это не «убрать адрес»
        print(_LAST)
        return 1
    print(f"вайтлист: {', '.join(cur) or '— (SSH открыт всем)'}")
    # при включённом фильтре удаление может запереть — проверкой входа, в настройки — после confirm;
    # фильтр выключен — список правится сразу
    try:
        got = fw.allow_remove(entries, None, trial.who())
    except RemoteError as e:
        if refused(e, LAST_ADDRESS):
            print(_LAST)
            return 1
        if refused(e, TRIAL_RUNNING):
            print(_BUSY)
            return 1
        if refused(e, ABSENT):
            return 1
        raise
    if got.trial is not None:
        trial.started(got.trial)
    return 0


def cmd_off(_args, link: Link | None = None) -> int:
    """Снять фильтр. Агент не принимает команды — аварийный рычаг: фильтр снимает
    сама команда (`firewall_lever`), запертый вход чинят именно так. Агент принял
    запрос и не ответил в срок — одна попытка, без повторов: исход неизвестен, рычаг
    при живом процессе не тянется, и человеку сразу говорится, что делать."""
    link = link or Link()
    try:
        fw = link.fw()
        with link.impatient():
            off = fw.disable(trial.who())
    except agentcli.Absent as e:
        if e.sent:
            raise                                    # исход неизвестен: второй раз не снимаем
        from tools import firewall_lever
        return firewall_lever.off()
    except RemoteError as e:
        if e.name == "timeout":
            raise Fail(trial.off_hung()) from None
        raise
    if off.trial is not None:                        # шла проверка входа — она снята вместе с фильтром
        print("проверка входа снята")
    r = off.refused
    line = ("фильтр снят, выход пользователей в интернет (NAT) оставлен" if r is None else
            f"NAT-only форма не применена: {trial.core_words(r.op, r.code, r.why, r.detail)}")
    print(f"  {line}")
    print("firewall.enabled: false — вход открыт со всех адресов (доступ не потерян).")
    print("Старые слои (ufw и т.п.) не возвращаются сами.")
    return 0


def cmd_rollback(_args, link: Link | None = None) -> int:
    try:
        rb = (link or Link()).fw().rollback(0, trial.who())
    except RemoteError as e:
        if not refused(e, TRIAL_GONE):
            raise
        rb = None
    if rb is None or not rb.fresh:                   # итог уже сообщён — проба кончилась раньше этого вызова
        print("проверки входа нет — откатывать нечего")
        return 0
    if rb.end.outcome == ROLLED:
        print("ОТКАТ: проверка входа снята, возвращено прежнее; в настройках ничего не менялось")
    elif rb.end.outcome == EXPIRED:
        print("срок проверки входа уже вышел — прежнее возвращено и без отката")
    else:
        print("проверку входа уже прервала другая смена таблицы файервола — откатывать нечего")
    return 0


COMMANDS = {
    "status": cmd_status, "setup": cmd_setup, "confirm": cmd_confirm,
    "apply": cmd_apply, "allow": cmd_allow, "deny": cmd_deny,
    "off": cmd_off, "rollback": cmd_rollback,
}


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None) -> int:
    """`caller` — вызывающая сторона к агенту (тесты); не названа — сокет агента."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if config.ROLE == "gateway":
        from tools import firewall_gw
        if not argv or argv[0] not in firewall_gw.GW_COMMANDS:
            print(firewall_gw.GW_DOC.strip())
            return 2
        try:
            return firewall_gw.GW_COMMANDS[argv[0]](argv[1:])
        except Exception as e:                        # noqa: BLE001
            print(f"[ОШИБКА] {e}")
            return 1
    if not argv or argv[0] not in COMMANDS:
        print(__doc__.strip())
        return 2
    link = Link(caller)
    try:
        return COMMANDS[argv[0]](argv[1:], link)
    except Fail as e:
        print(f"[ОШИБКА] {e}")
    except agentcli.Absent as e:
        print(f"[ОШИБКА] {agentcli.absent_text(e)}")
    except RemoteError as e:
        print(f"[ОШИБКА] {trial.words(e, link.op)}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
