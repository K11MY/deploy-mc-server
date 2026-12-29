# Minecraft 26.4.1 NeoForge server

Ansible playbooks that install, back up and upgrade the server, and build the mod packs for players.

| File | Purpose |
|---|---|
| `vars/main.yml` | Versions, memory, backup time, server settings |
| `vars/mods.yml` | Pinned mods with checksums |
| `site.yml` | Install, or apply a settings change |
| `upgrade.yml` | Back up, upgrade, and roll back if the server does not start |
| `tools/check-updates` | List newer mod and NeoForge builds; changes nothing |
| `tools/apply-updates` | Change the pinned versions in `vars/` |

## Install

    apt install ansible-core
    ansible-playbook site.yml -e accept_eula=true

`accept_eula=true` means you accept the [Minecraft EULA](https://aka.ms/MinecraftEULA).
Voice chat also needs UDP 24454 open in the firewall. The player packs are written to `../client-pack`.

## Update mods

    tools/check-updates
    tools/apply-updates jade spark      # or --all, and/or --neoforge
    git diff                            # review
    ansible-playbook upgrade.yml -e accept_eula=true
    git commit -am "Update mods"

If the upgrade rolls back, run `tools/apply-updates --undo`. Send players the new pack when a mod they use changed.

A mod pinned to a release is only moved to newer releases; one pinned to a beta can also move to newer betas.
A new Minecraft version is not handled here: test it as a separate install with a copy of the world.

## Logs

    journalctl -u minecraft-26-4-1 -f
