# Heroku modules

Этот репозиторий содержит отдельные Python-модули для Heroku Userbot.

## Установка

В старой версии загрузчика Heroku нужно указывать **прямую Raw-ссылку на конкретный файл**, а не ссылку на репозиторий и не обычную GitHub-страницу файла.

Используй эти ссылки:

- **YourProfile** — https://raw.githubusercontent.com/maxikode/heroku-some-good-mods-/main/profile.py
- **TestMod** — https://raw.githubusercontent.com/maxikode/heroku-some-good-mods-/main/testmod.py

Пример команды (вставь ссылку нужного модуля):

```text
.dl https://raw.githubusercontent.com/maxikode/heroku-some-good-mods-/main/testmod.py
```

Не используй:
- ссылку на корень репозитория: загрузчику не хватает имени файла и ветки;
- ссылку вида `github.com/.../blob/...`: это HTML-страница GitHub, а не исходный Python-код.

## Что находится в репозитории

- `profile.py` — создание, отправка и удаление профиля Telegram Rich Message.
- `testmod.py` — статическая проверка Python-файла на подозрительные конструкции. Проверяемый файл только читается в память и не запускается.

## Важно

Статический анализ в `.testmod` не является гарантией безопасности и не обнаруживает все возможные вредоносные действия. Не устанавливай модули, которым не доверяешь.
