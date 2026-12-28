# Обвязка тестов модулей агента

Тест модуля поднимает модуль его сборкой (`agent/<модуль>/build.py` → `Built`) и проверяет то, что видно
по договору: ответ операции, отказ и его код и данные, выпущенные события и сигналы, вызовы соседей и
службы хоста. Внутренние таблицы, ключи и закрытые файлы модуля тест не трогает.

| часть | что даёт |
|---|---|
| `stand(build, имя, tmp_path, **аргументы build)` | модуль над временной базой схемой ядра, стоящими часами, событиями по каталогу (строгий режим), настройками из словаря, ручным планировщиком |
| `fake(Протокол)` | сосед по договору: `answer`, `answer_with`, `refuse`, `raises`; незаданный вызов — `Unprogrammed`; журнал `calls`, `calls_of(op)`, `ops()`; `programmed(op)` — задан ли исход (стенд ставит умолчание только незаданному) |
| `FakeHost()` | на месте клиента службы хоста: `of(модуль, Api)` сверяется с `awgbot.core.<модуль>.api`; `answer("iface.heads", …)`, `refuse("host.port_busy", "failed", why=…)` → `HostRefused`; `reset("host.boot")` — забыть заданные исходы операции |
| `refused(st.api.op, …)` | отказ операции глазами клиента: `ApiError` тела как есть, отпущенный телом `HostRefused` — формой хука диспетчера (`kernel.host.api_error`: `unavailable{via: core, op, code, why, detail}`) |
| `bound(impl)`, `plugged(absent, impl)`, `unbound()` | места портов `Bind`/`Plug` |
| `FakeClock` | `st.clock.shift(minutes=31)`; назад — отказ; `monotonic` — монотонные часы над тем же «сейчас» (параметр `monotonic` сборки) |
| `EventLog` | `st.events.kinds()`, `of(kind)` (у записи `to` — адресаты, как их поймёт очередь: не названы — администратор), `signals()`; не по каталогу — `EmitError` на месте выпуска |
| `ManualSched` | `st.tick("модуль.такт")`, `st.commit_of("сосед")` → `st.sched.woken()`, `run_woken()`; просьбы модуля — `requests` |
| `DictConf` | `settings={ключ: значение}` — только объявленные ключи модуля; `st.conf.change(ключ, v)` — правка мимо модуля |
| `tests5.kit.hostlog` | `HostLog` — предок сцены стенда: журнал вызовов подставной службы хоста, заданные отказы (`refuse`, `allow`), отметки вызовов внутри транзакции базы; `refusal(op, …)` — отказ для ответа сцены |
| `tests5.kit.taskrun` | `TaskRun(задача)` — долгая задача модуля в потоке теста с остановкой, как у ядра; `wait(условие, срок)` — дождаться факта из её потока |
| `tests5.kit.codecs` | кодеки методов договоров продукта — один раз на процесс прогона (`share(monkeypatch.setattr)`): стенд, который поднимает диспетчер агента в каждом тесте, не строит их заново |
| `tests5.kit.arch` | помощники сторожей архитектуры `tests5/arch/`: разбор наследования и импортов дерева продукта и тестов (`imports_of` — прямые, отложенные, строкой, цепочкой; `suite_trees()`; `parsed(текст)` — дерево файла продукта, разобранное один раз на процесс, только для чтения), сверка с закрытым перечнем и потолком |
| `tests5.kit.shell` | обвязка тестов скриптов поставки (`tests5/scripts/`): `flat()` — `awg-bot.sh` со склеенными `install/lib/*.sh`, `core_value`/`core_globals`/`core_paths_into` — глобальные core и пути хоста под каталогом теста, `fake_cmd` — подставная программа без проверки первого запуска, `tmp_env` — временное в каталоге теста, `SH` — dash, где он есть; подставные `nft`/`ip`/`awg`/`systemctl` и эталоны вызовов — `tests5.kit.shkit`, `shfake`, `shcases` (эталоны — `tests5/fixtures/shsnap/`), сверка входов и выходов скриптов — `tests5.kit.shiface` |

Исходы одной операции соседа или службы хоста берутся по порядку, последний остаётся на следующие вызовы.

Операция в своём процессе (`@internal`) с деревом JSON в подписи (`slots.say(body: Mapping[str, Json])`), которое
кодек провода не передаёт, сверяется по частям: дерево JSON — формой (`None`, `bool`, `int`, `str`, списки, словари
со строковыми ключами), прочие аргументы и ответ — кодеком; обёртка мимо `fake` для таких операций не нужна.

Исход, заданный после уже заданных, встаёт за ними в очередь. Сменить ответ посреди теста — `reset`:
`peers.reset("alive").answer("alive", False)` забывает заданные исходы операции (журнал вызовов остаётся).
Порт из одного `__call__` (достройщик кода, «есть ли у участника профиль», «кого называет пара») методов
без «_» не имеет, и `fake` его не берёт — для него `fake_call(Протокол)` из `tests5.kit.neighbour`: тот же
сценарий без имени операции (`answer`, `answer_with`, `refuse`, `raises`, `reset()`), вызов сверяется с
подписью `__call__`, `calls` — кортежи аргументов по порядку вызовов.

## Пример

```python
from tests5.kit import FakeHost, bound, fake, stand
from awgbot.agent.updates import build as updates_build
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates._host import core as updates_core
from awgbot.agent.slots import api as slots_api
from awgbot.core.model import Ran


def test_a_found_release_is_told_once(tmp_path):
    """Цена ошибки: администратор получает «вышел выпуск» на каждом такте проверки."""
    host = FakeHost()
    host.answer("update.state", …)                          # ответы службы хоста по сценарию
    slots = fake(slots_api.Api)
    slots.answer("fleet", ())
    st = stand(updates_build.build, "updates", tmp_path,
               host=updates_core.Core(host), slots=slots, routing=None, migration=None,
               telegram=fake(telegram_api.Api),
               settings={"app.updates.poll_hour": 4})
    st.tick("updates.check")
    st.tick("updates.check")
    assert st.events.kinds() == [("evt_softwareUpdate_available", "")], "о выпуске сказано не один раз"
    assert host.ops() == ["update.state", "update.state"]
```

Правила: текст для человека тест не цитирует (слова — у бота, у агента проверяются коды); заглушки
ключей и секретов — словом `DUMMY` или сборкой в коде; адреса — из 192.0.2.0/24, 198.51.100.0/24,
203.0.113.0/24; время — только через `st.clock`, ожидания — событиями, а не паузами.

## Дополнения по ходу сборки стороны шлюза
- `fake(Протокол)`: у операции в своём процессе (`@internal`) аргумент или ответ типа, который провод не возит вовсе
  (словарь с ключами-перечнем — окружение обвязки; запись со словарём внутри — снимок, раздел документа), сверяется
  видом значения: запись — экземпляр своего класса, словарь — словарь, набор — кортеж или список. Обёртка мимо сверки
  стенду не нужна.
- `stand(..., neighbours={...})`: аргументы сборки словарём — для соседа, чьё имя аргумента занято самим стендом
  (`settings`, `clock`, `role`, `strict`, `definition`).
