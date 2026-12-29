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
