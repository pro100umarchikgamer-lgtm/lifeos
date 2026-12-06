# ULADIM · Р17-COMPOSE01

Цель выпуска сайта `getuladim.space` и `@ULADIMTasksBot` остаётся `cd6003d9b970654a25a3f8feb44860aa966c4e62`. В этом коммите изменён только пакет Work. Прежний пакет `953a8e151860538a73943424c003c6ebc8e2a427` сохранён. [Предыдущий пакет](https://github.com/pro100umarchikgamer-lgtm/lifeos/commit/953a8e151860538a73943424c003c6ebc8e2a427)

## Что проверяется

| Контейнер | Обязательный проект и роль | Обязательный working_dir |
| --- | --- | --- |
| `lifeos-db-1` | `lifeos / db` | `/etc/uladim` |
| `lifeos-api-1` | `lifeos / api` | `/opt/uladim/releases/c0a7f33` |
| `lifeos-telegram-worker-1` | `lifeos / telegram-worker` | `/opt/uladim/releases/c0a7f33` |
| `lifeos-mail-1` | `lifeos / mail` | `/opt/uladim/releases/c0a7f33` |

Каталоги БД, API и worker сообщены Work после чтения на `srv2139270`. Правило mail взято из прежнего пакета. Его фактический каталог, списки файлов, хеши и сведения о томе ещё должен подтвердить Work.

Пакет читает упорядоченный список Compose-файлов из меток каждого контейнера и требует, чтобы вычисленный `docker compose config --hash=ROLE` совпал с меткой `config-hash`. При наличии метки env используются зарегистрированные файлы. При её отсутствии применяются документированные `/etc/uladim/database.env` для БД и `/etc/uladim/production.env` для остальных ролей. Такой ввод принимается только при совпадающем хеше. Действующие файлы и резолвинг сохраняются раздельно. При изменении файлов или совпадении только части ролей выпуск блокируется.

До остановки писателей фиксируются ID и образ БД, точный writable mount `lifeos_pgdata`, созданный экземпляр тома, хеш Compose, время запуска контейнера, политика перезапуска и время старта postmaster. PostgreSQL должен быть writable primary, а его фактический каталог данных — внутри ожидаемого тома. Отпечаток сверяется до и после перехода, а также до и после отката. Compose пересоздаёт только API и worker с `--no-deps`. Mail возвращается в тот же контейнер.

## Читающая квитанция Work

Сначала запустить из корня проверенного checkout этого пакета на `srv2139270`.

```bash
sudo -n python3 deploy/hostinger/release-web-telegram.py cd6003d9b970654a25a3f8feb44860aa966c4e62 --preflight
```

Команда читает метаданные и SQL-статус. Она не создаёт checkpoint, не останавливает контейнеры и не мигрирует БД. В квитанции нужны четыре строки с именем и ролью, каталогом, списком `-f` в исходном порядке, путями env-файлов и совпавшим Compose hash. Строка БД содержит том, режим, время запуска, полные подтверждённые ревизии API и worker, количество миграций и последнюю `032_telegram_calendar_lead.sql`.

Если команда вернёт `BLOCKED` до печати этих полей, Work может сохранить отдельную читающую квитанцию. Эти точечные форматы показывают только метки и сведения о томе. Выводить `Config.Env`, открывать env-файлы или печатать полный `docker compose config` для квитанции не требуется.

```bash
for role in db api mail telegram-worker; do
  sudo -n docker inspect --format '{{.Name}} id={{.Id}} image={{.Image}} project={{index .Config.Labels "com.docker.compose.project"}} role={{index .Config.Labels "com.docker.compose.service"}} dir={{index .Config.Labels "com.docker.compose.project.working_dir"}} files={{index .Config.Labels "com.docker.compose.project.config_files"}} env_files={{index .Config.Labels "com.docker.compose.project.environment_file"}} hash={{index .Config.Labels "com.docker.compose.config-hash"}}' "lifeos-${role}-1"
done
sudo -n docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}type={{.Type}} name={{.Name}} driver={{.Driver}} target={{.Destination}} rw={{.RW}}{{end}}{{end}} started={{.State.StartedAt}} restarts={{.RestartCount}} policy={{.HostConfig.RestartPolicy.Name}}' lifeos-db-1
sudo -n docker volume inspect --format '{{.Name}} driver={{.Driver}} created={{.CreatedAt}}' lifeos_pgdata
sudo -n docker exec lifeos-db-1 psql -XqAt -v ON_ERROR_STOP=1 -U postgres -d lifeos -c "SELECT current_database(), current_user, current_setting('transaction_read_only'), pg_is_in_recovery(), pg_postmaster_start_time(); SELECT count(*), max(version) FROM schema_migrations;"
```

## Штатное окно и команда выпуска

Запуск допустим после `PASS` читающей квитанции, на исходных API `7f4c96dddfaab4d925acf1b991496f3c056c41b0`, worker `2137ac13690d20ed546531733c263e3a30fe29ee` и точной схеме 032. Остановить остальные процедуры выпуска и записи на всё окно. Work выбирает один пакет для окна. Сохраняется общий lock `/run/lock/uladim-release.lock`. Для старых ручных средств, не использующих этот lock, требуется отдельное подтверждение их остановки.

После подтверждения окна выполнить одну команду из checkout этого пакета.

```bash
sudo -n python3 deploy/hostinger/release-web-telegram.py cd6003d9b970654a25a3f8feb44860aa966c4e62 --window-confirmed
```

Сохраняются строгая сверка CI, базовых ревизий и единственного worker, свежий бэкап с SHA‑256, проверка полного GCM и оглавления PostgreSQL, проверка 035, health API, запуск worker и возможность возврата прежних образов. Результат на хосте остаётся `PENDING` до проверки Work. Перед открытием записей Work отдельно проверяет сайт, вход, PWA, `/docs#statement`, оба SHA и живую работу бота. Публичный Telegram Login остаётся закрытым. Настройки BotFather, сети, APK, магазина, платежей и UVD не входят в выпуск.

Для возврата образов в том же окне используется флаг `--rollback` вместе с `--window-confirmed`. Откат сохраняет 035 и записи после снимка. Подписанный Mini App временно недоступен на старом API. Возврат дампа, переключение тома, рестарт PostgreSQL и обратные миграции не входят в эту команду.

## Доказательства

- **PASS** 22 теста защит. Реальный Compose вычислил четыре хеша раздельных синтетических конфигураций. Docker-метаданные топологии были синтетическими. Совместимый rollback в тесте переключает только API и worker.
- **BLOCKED** воспроизведён для чужого проекта, перепутанной роли или каталога, несовпадающих Compose-хешей, чужого тома, нового экземпляра тома с тем же именем, рестарта или режима standby БД и занятого lock.
- **PASS** изолированный PostgreSQL 17.12 прошёл переход 032→035, повтор, проверку свежего снимка и запуск прежних API/worker поверх 035 с сохранением записей и отзыва привязки. У контейнера PostgreSQL и postmaster сохранились ID, время запуска, режим и политика перезапуска. Читающая проверка polling lock отдельно проверена на том же локальном PostgreSQL.
- **PENDING Work** реальные конфиги и том `srv2139270`, фактический бэкап, живые браузер и бот. Репетиция работала с синтетическими данными и локальным PostgreSQL.

[Обезличенные доказательства](release-web-telegram-compose01-evidence.json) · [Подтверждённый Web CI](https://github.com/pro100umarchikgamer-lgtm/lifeos/actions/runs/47523200229) · [Core PR](https://github.com/pro100umarchikgamer-lgtm/lifeos/actions/runs/47523200241) · [Core push](https://github.com/pro100umarchikgamer-lgtm/lifeos/actions/runs/47523198034)
