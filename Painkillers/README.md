# Painkillers

Тёмный графический интерфейс для [zapret-discord-youtube](https://github.com/Flowseal/zapret-discord-youtube)
(Windows 10/11). Заменяет ручной запуск `general*.bat` и интерактивное меню `service.bat` одним окном.

Painkillers — тонкая оболочка: он вызывает штатные `general*.bat`, `utils\test zapret.ps1`,
`winws2.exe` и те же команды `sc`/`net`/`netsh`, что и `service.bat`. Файлы в `bin\`, `lua\`
и существующие `.bat` он **не изменяет**. Список стратегий строится сканированием `general*.bat`
при каждом запуске.

## Установка

1. Скачайте и распакуйте архив запрета (zapret-discord-youtube) в папку **без кириллицы и не в OneDrive**,
   например `C:\zapret`.
2. Положите `Painkillers.exe` **рядом с папкой запрета** или **внутрь неё**:

   ```
   C:\zapret\Painkillers.exe          ← внутри папки запрета
   C:\zapret\service.bat
   ```
   или
   ```
   C:\Tools\Painkillers.exe           ← рядом
   C:\Tools\zapret-discord-youtube\service.bat
   ```
   Если папка не найдена, приложение предложит указать её вручную (путь запоминается).
3. Запустите `Painkillers.exe`. Windows запросит права администратора (UAC) — они нужны для WinDivert и служб.

### Антивирус
Антивирусы часто считают WinDivert «потенциально нежелательной программой» и удаляют
`bin\WinDivert64.sys`. Если приложение пишет, что файла нет, добавьте папку с запретом в исключения
(или отключите детект PUA) и распакуйте архив заново. Painkillers проверяет это при старте.

## Что где

| Экран | Назначение |
|---|---|
| Главная | Запуск/остановка выбранной стратегии, средний пинг, ошибки, Game Filter, IPSet Filter, YouTube WS, автозапуск |

На главном экране кнопка пульсирует в такт среднему пингу: чем выше пинг, тем медленнее ритм (≈0,8 с при 40 мс, 2,4 с при 300 мс и выше). Цвет кольца показывает качество: лайм — до 120 мс, янтарь — до 250 мс, коралл — выше. Рядом с пингом рисуется график последних замеров.
| Стратегии | Все `general*.bat`, поиск и фильтры, запуск, тесты всех стратегий, установка в автозапуск |
| Сервис | Обновление hosts и `ipset-all.txt`, диагностика, очистка кэша Discord, обновления, удаление служб, журнал |
| Тесты | Штатный тестер (стандартные тесты по `utils\targets.txt` и DPI-чекеры), результаты по стратегиям, запуск/установка лучшей |

Настройки хранятся там же, где у `service.bat`: `utils\game_filter.enabled`, `utils\youtube_ws.enabled`,
`utils\check_updates.enabled`, `lists\ipset-all.txt`. Собственные данные приложения (выбранная стратегия,
результаты тестов, журнал) — в `%LOCALAPPDATA%\Painkillers`.

Файл `hosts`, как и в `service.bat`, автоматически не изменяется: при расхождении открываются Блокнот
со свежим содержимым и Проводник с файлом `hosts`.

## Сборка

Нужны Windows, Python 3.10+ и доступ к PyPI/GitHub.

```
build.bat
```

Скрипт создаёт `.venv`, ставит зависимости и запускает
`pyinstaller Painkillers.spec`. Результат — `dist\Painkillers.exe` (один файл, манифест `requireAdministrator`).

Сборку можно выполнить и на GitHub: workflow `.github/workflows/build.yml` (запуск вручную или по тегу `v*`).

Запуск из исходников (из консоли администратора): `python -m painkillers` (после `pip install -r requirements.txt`).

Проверки без Windows: `python -m unittest discover -s tests -v` (бэкенд; путь к репозиторию — `ZAPRET_REPO`);
`python tools/offscreen_check.py <папка_запрета> screens` — скриншоты четырёх экранов.
