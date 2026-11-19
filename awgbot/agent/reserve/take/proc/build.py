"""build.py — сборка процесса открытия (`take/proc`); её зовёт вход программы (`main.py`).

    proc = take.proc.build.build(intake, steps, host, dns, boxes, seal, guest, clock,
                                 mono=time.monotonic, sleep=time.sleep, paths=paths)
    exit_code = proc.run(data)

Аргументы по договору (`api.py`): `intake: Intake` (в теле зовётся только `line(K_WAIT_S)` — вторая строка на пути
`await_k`; `data()` зовёт вход программы до `run`), `steps: Steps` (в теле — только `step`; `started()` тело не
зовёт: момент старта процесс берёт у `clock`), `host: ProcHost`, `dns: ProcDns`, `boxes: pair.keys.api.Boxes`,
`seal: package.api.Seal`, `guest: api.GuestDb` (`opener(файл базы, paths.guest_jrn)` — один раз, когда база уже в
хранилище; `admin(файл базы)` — после журнала), `clock: kernel.clock.Clock` (`moment()` — один раз, в начале `run`),
`mono` — монотонные часы, `sleep(seconds)` — пауза, `paths: model.ProcPaths`.

Что нужно знать сверх договора:
- порядок шагов: [`eph`] → `key{by}` → `parts{ifaces}` → [`journal`] → `store` → `clone_up{ifaces, j*}` →
  [`record_try` → [`record_wait{detail}`] → `record_set` → `record_fact`] → `done[{record_skipped}, j*]`; `fail{fail,
  pre_m, record_changed, detail}` — последним шагом, `run` отвечает 1; шаги до `clone_up` включительно несут
  `pkg_gen`; `j*` — итог сборки по журналу (`jgap`, `jlost`, `jtail`, `jbtail`, `jggap` из `Opened`; без журнала —
  нули);
- путь ключа: ровно одно из `shares`, `code`, `await_k`, `k`; ничего — `no_secret`, больше одного — `input` (оба с
  `pre_m`). `pre_m` — на путях `shares`, `code` (и без пути) до того, как `M` собран; на `await_k` и `k` — никогда;
- пакет — файл `paths.pkg` (нет или не читается — `pkg_missing`; заголовок — `Seal.header`, не прочитан или его
  поколение не `OpenData.pkg_gen` — `pkg_form`, до ключа и до шага `eph`);
- `await_k`: разовая пара X25519 (`nacl.public.PrivateKey`), шаг `eph{eph: открытая часть hex}`, затем
  `intake.line(K_WAIT_S)`: `None` или пусто — `key_timeout`, не hex — `key_form`, `Seal.open_sealed_k(закрытая часть,
  конверт, поколение, data.oid)` отказал — `wrong_key`; `k` — hex 32 байт, иначе `key_form`;
- точки: x в 1…255 и y hex — иначе `share_form`; меньше двух или повтор x — `shares_few`; ящик не hex —
  `shares_mismatch`; `Boxes.by_shares` — `KeysError(form)` → `shares_few`, `seal` → `shares_mismatch`; после сборки —
  `Boxes.odd_shares` с теми же точками: каждая несошедшаяся — строка stderr «точка шлюза N …» / «точка второго
  сервера …» (только номер); отказ сверки — молча. Код: точка не hex — `share_form`; ящик не hex или `Boxes.by_code`
  отказал — `code_wrong`. `M` собран → `Seal.open_k` (отказ — `wrong_key`), настройка записи — `OpenData.dns`, нет
  её — `Seal.open_dns` (отказ — `pkg_form`);
- части: `Seal.open_parts` (отказ — `pkg_form`; `K` данный или из конверта и отказ `seal` — `wrong_key`), `vpn` —
  `wire.pair.pkg.vpn_decode`, части `PARTS` кроме необязательных и двоичных (`db`, `ui`) — словари, иначе
  `pkg_part`; часть `jrn` — словарь полей `SnapMarks` (иначе `pkg_part`); токен — `conf.bot` по таблице пакета
  (`env`: `BOT_TOKEN`);
- база: при части `jrn` — реплика `db` пакета в хранилище и журнал (`guest.opener(store/data/bot.db,
  paths.guest_jrn).build(тот же файл, K, отметки, paths.keep_jrn, paths.guest_jrn, button=data.await_k, cut=момент
  старта у вида code, иначе None)`; `OpenerFailed` — `journal`); без неё — снимок `paths.rep`, если открылся `K` и
  его `pkg_gen` не меньше поколения пакета (поле `ui` снимка — hex части интерфейса), иначе реплика `db` (отказ или
  пусто — `replica`) и двоичная часть `ui`, если есть;
- хранилище: `host.store_mount(data.nets, core.zone.model.store_mb(размер базы))` до записи (отказ — `store`);
  файлы — под `paths.store` по именам `guest.layout` (настройки — по раскладке частей, `store.conf_files`); сбой
  записи — `store`; сертификат — `host.webhook_cert(data.self_host or "awg-bot")` (отказ — `zone`); токен из
  `conf.bot` — `token` до монтирования; администратор — `guest.admin(файл базы)` после журнала и до шага `store`
  (`None` или исключение — `no_admin`);
- клон: `host.take(data.nets, TakeSpec)` — клоны всех интерфейсов части `vpn` (основной первым, зонды — на клон
  при `probe_resp`), `dns`/`upstreams`/`admin` части `vpn`, `channel_port` входа, `probe_addr` — `probe_resp`,
  `probe_port` — порт ответчика из цифр кворума основы (`app_guest`), потолки — по размеру базы после журнала;
  отказ (`HostRefused` или `ProcRefused`) — `zone`;
- запись: на путях `shares`/`code` при `set_record` и `target` настройка «вручную» или её нет — `dns_manual` (после
  `clone_up`); меняется, если `set_record`, `target` и настройка есть; иначе `done{record_skipped}` и при `tg_take`
  отметка `host.guest_put("tg_take", b"1")` до `done`. Смена — `record.change`: `dns.apply_s(conf)` — срок до
  `record_try`; `dns.put` — явный отказ (`DnsApiError.known`) — `dns_provider`, `not_supported` — `dns_manual`, иное
  исключение — исход не известен; `dns.probe(name, target)` — факт (`fault is None and target in addrs`); пауза
  между чтениями — `sleep(min(остаток, случайное в FACT_POLL_S))`, последнее чтение — на сроке; после `record_set`
  отказ несёт `record_changed`; отметка `tg_take` после `record_fact` (отказ — `zone` с `record_changed`);
- секреты в шаги не идут; непредвиденное исключение — `fail{other, detail: имя типа}`.
"""
from __future__ import annotations

from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.package.api import Seal
from awgbot.agent.reserve.pair.keys.api import Boxes
from awgbot.agent.reserve.take.proc.api import GuestDb, Intake, Proc, ProcDns, ProcHost, Steps
from awgbot.agent.reserve.take.proc.model import ProcPaths
from awgbot.agent.reserve.take.proc.proc import Proc as Body


def build(intake: Intake, steps: Steps, host: ProcHost, dns: ProcDns, boxes: Boxes, seal: Seal, guest: GuestDb,
          clock: Clock, *, mono: Callable[[], float], sleep: Callable[[float], None], paths: ProcPaths) -> Proc:
    return Body(intake=intake, steps=steps, host=host, dns=dns, boxes=boxes, seal=seal, guest=guest, clock=clock,
                mono=mono, sleep=sleep, paths=paths)


__all__ = ["build"]
