# GID reputation checker

This module uses the logged-in Telegram account to ask @gidbanbot for a username reputation result.

## Commands

- `.ssave @username` — manually check one username.
- `.ssave_on` — snapshot the currently existing private dialogs and enable checks for private dialogs that appear afterwards.
- `.ssave_off` — disable automatic checks. The saved snapshot remains until the next `.ssave_on`.

## Setup

1. Load `gid.py` using the direct Raw URL:
   `https://raw.githubusercontent.com/maxikode/heroku-some-good-mods-/%23gid/gid.py`
2. Open @gidbanbot from the same Telegram account and press Start if required.
3. Run `.ssave @username` once to verify that the bot is accessible.
4. Run `.ssave_on` to enable automatic checks.

Automatic results are sent to Saved Messages. Chats without a public username cannot be checked automatically.

## Result mapping

- `Репутация: мошенник` or `добавлен в скам-базу` → scam-list warning.
- `Репутация: чист` → clean.
- `Репутация: надежный` / `Репутация: надёжный` → reliable.
- Any other response or timeout → unknown.

A bot's reputation label is a third-party database result, not proof of wrongdoing or a guarantee of safety.
