# Run "just" to see every command.

service := "minecraft-26-4-1"

[private]
default:
    @just --list --unsorted

# Install Ansible (first time only)
setup:
    apt-get install -y ansible-core

# Install the server, or apply changes made in vars/
install *args:
    ansible-playbook site.yml {{args}}

# List newer mod and NeoForge builds; changes nothing
check:
    tools/check-updates

# Pin newer versions: just update jade spark | --all | --neoforge
update +mods:
    tools/apply-updates {{mods}}

# Put back the versions from before the last update
undo:
    tools/apply-updates --undo

# Back up, apply the pinned versions, roll back if the server fails to start
upgrade *args:
    ansible-playbook upgrade.yml {{args}}

# Rebuild the player packs only
pack:
    ansible-playbook site.yml --tags client-pack

# Back up now (stops the server briefly)
backup:
    systemctl start {{service}}-backup.service

# Show whether the server is running
status:
    systemctl status {{service}}.service --no-pager

# Follow the server log
logs:
    journalctl -u {{service}}.service -n 100 -f
