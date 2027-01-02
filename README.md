# Minecraft 26.4.1 NeoForge server

Ansible playbooks that install, back up and upgrade the server, and build the mod packs for players.

| File | Purpose |
|---|---|
| `vars/main.yml` | Versions, memory, backup time, server settings |
| `vars/mods.yml` | Pinned mods with checksums |
| `justfile` | Short commands for everything below |
| `site.yml` | Install, or apply a settings change |
| `upgrade.yml` | Back up, upgrade, and roll back if the server does not start |
| `src/mcserver/` | The Python tools: status, dashboard, updates, maps and daily puzzles |
| `src/mcbot/` | Discord bot: `bot.py` posts, `slash.py` answers commands, `games.py` runs the daily games |
| `tools/discord-setup` | Stores the Discord webhook, behind `just discord` |
| `tests/` | Tests for the tools and the bot |
| `molecule/` | Installs everything on a clean machine and starts a real server |

## Install

Read the [Minecraft EULA](https://aka.ms/MinecraftEULA). If you accept it, set `accept_eula: true` in `vars/main.yml`, then:

    apt install just
    just setup
    just install

Voice chat also needs UDP 24454 open in the firewall. The player packs are written to `../client-pack`.
Run `just` to list every command.

## Update mods

    just check
    just update jade spark      # or --all, and/or --neoforge
    git diff                    # review
    just upgrade
    git commit -am "Update mods" && git push

If the upgrade rolls back, run `just undo`. When a player mod changed, raise `pack_version` in `vars/main.yml`,
run `just pack`, and send players the new pack. Changes to client-only mods and shaders need no `just upgrade`.

A mod pinned to a release is only moved to newer releases; one pinned to a beta can also move to newer betas.
A new Minecraft version is not handled here: test it as a separate install with a copy of the world.

## Monitor

    just ui                     # full-screen dashboard; t switches theme, or set dashboard_theme in vars/main.yml
    just health                 # status, plus errors and crash reports from the last 24 hours
    just status                 # players, memory, crashes, backup, disk
    just errors                 # or: just errors "3 days ago"
    just players
    just lag
    just backups
    just logs                   # follow live
    just cmd whitelist add NAME # run any server command; just cmd alone opens a console with the live log

A timer checks every minute that the server answers, and restarts it after three failed checks in a row.
A server you stop with `systemctl stop` stays stopped.

## Discord bot

Posts joins, deaths, a daily recap, and whether the server is down, back or was restarted. `bot_posts` in
`vars/main.yml` chooses which game events are posted.
Warnings about disk space, memory, backups, lag, voice chat, crash reports, monitoring and reboots never go to the chat: the bot sends them to its owner as private
messages. On `bot_weekly_day` it also sends its owner a report: problems, who played, world size, free space, backups, and newer mods. This needs the bot token below. `just discord` can send them to a private channel instead.
It runs in a Podman container and can only read the server's log and a status file; it can only ask for a restart or for known mod updates, which GitHub must pass first.

    just bot-install            # also part of just install
    just discord                # paste the webhook URL; it is stored outside this repository
    just bot                    # what it has posted

For slash commands (`/status`, `/who`, `/playtime`, `/deaths`, `/achievements`, `/player`, `/top`, `/restart`, `/update`), create an application in the
[Discord Developer Portal](https://discord.com/developers/applications), copy its bot token, run `just discord-bot` and open the link it prints.

`/whereisthis`, `/playerdle` and `/whodidmore` are daily games made from the real world and player statistics by `src/mcserver/dailygames.py`, for each day in
`bot_timezone`. They are prepared from 23:50 and change at exactly 0:00:00. `/games` is the leaderboard. Maps can show any explored place, bases included.

The container is built from `Dockerfile`. The server builds its own copy with `just bot-install`; GitHub also publishes one to
`ghcr.io/k11my/minecraft-discord-bot` from `main`, after every check has passed.

`/restart` works only for the Discord account that owns the bot. The bot cannot restart anything itself: it leaves a request file, and
a systemd unit on the server acts on it, at most once every two minutes and never during a backup.

`/update` also works only for the owner, and in two steps. The server looks for newer versions every six hours, and the bot sends its owner a
private message about each new one, with links to what changed.

1. Choose the updates and press **Test these**. The server pins them in a commit on the branch `mod-updates`, and GitHub Actions installs that on a
   clean machine. The live server is not changed. The bot sends the result.
2. If it passed, `/update` offers **Install now**. That runs `just upgrade` with exactly the tested commit, so there is a backup first and the old versions
   return if the server does not start. Then the commit goes to `main`, and if players need a new pack, the bot sends the owner the CurseForge zip.

The server needs push access to this repository for that. Details are in `bot/last-update.log`.

Before a planned restart (backup, update, `/restart`, `just restart`) players see a countdown in the game, `restart_warning_minutes` long. It is skipped when
nobody is online. The daily backup starts that much earlier, so that the server stops at `backup_time`.

Create the webhook in Discord under Server Settings > Integrations > Webhooks. Anyone who has the URL can post to the channel.
`just timezone AEDT` sets the time zone for the daily recap. AEDT means Sydney time, which switches to AEST and back by itself;
AEST means Brisbane time, which has no daylight saving. The recap time is `bot_recap_time` in `vars/main.yml`.

## Develop

The Python code is one [uv](https://docs.astral.sh/uv/) project; `uv.lock` pins every package.

    just test                   # lint and tests, about 20 seconds
    uv lock --upgrade           # move to newer packages

GitHub runs these on every push, then installs the whole playbook on a clean Ubuntu machine with Molecule: it starts a real Minecraft
server, checks that a second run changes nothing, and does a full upgrade. Only then is the bot's image published.
Nothing is deployed to your server automatically: run `git pull && just install` there.
