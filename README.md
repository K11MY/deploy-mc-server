# Minecraft 26.4.1 NeoForge server

Ansible playbooks that install, back up and upgrade the server, and build the mod packs for players.

| File | Purpose |
|---|---|
| `vars/main.yml` | Versions, memory, backup time, server settings |
| `vars/mods.yml` | Pinned mods with checksums |
| `justfile` | Short commands for everything below |
| `site.yml` | Install, or apply a settings change |
| `upgrade.yml` | Back up, upgrade, and roll back if the server does not start |
| `tools/dashboard` | Full-screen dashboard behind `just ui` |
| `tools/server-status` | Health summary behind `just status` |
| `bot/` | Discord bot: `bot.py` posts, `slash.py` answers commands |
| `tools/discord-setup` | Stores the Discord webhook, behind `just discord` |
| `tools/check-updates` | List newer mod and NeoForge builds; changes nothing |
| `tools/apply-updates` | Change the pinned versions in `vars/` |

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

A timer checks every minute that the server answers, and restarts it after three failed checks in a row.
A server you stop with `systemctl stop` stays stopped.

## Discord bot

Posts joins, deaths, a daily recap, and alerts (server down, crashes, failed backups, lag, full disk). `bot_posts` in
`vars/main.yml` chooses which game events are posted.
It runs in a Podman container and can only read the server's log and a status file; it cannot control the server.

    just bot-install            # also part of just install
    just discord                # paste the webhook URL; it is stored outside this repository
    just bot                    # what it has posted

For slash commands (`/status`, `/who`, `/playtime`, `/deaths`, `/achievements`, `/player`, `/top`), create an application in the
[Discord Developer Portal](https://discord.com/developers/applications), copy its bot token, run `just discord-bot` and open the link it prints.

`/whereisthis` and `/playerdle` are daily games made from the real world and player statistics by `tools/dailygames.py`, at midnight in
`bot_timezone`. `/games` is the leaderboard. Maps skip places where people have spent 30 minutes or more, so they do not give bases away.

The container is built from `bot/Dockerfile`. The server builds its own copy with `just bot-install`; GitHub also publishes one to
`ghcr.io/k11my/minecraft-discord-bot` whenever `bot/` changes.

Create the webhook in Discord under Server Settings > Integrations > Webhooks. Anyone who has the URL can post to the channel.
`just timezone AEDT` sets the time zone for the daily recap. AEDT means Sydney time, which switches to AEST and back by itself;
AEST means Brisbane time, which has no daylight saving. The recap time is `bot_recap_time` in `vars/main.yml`.
