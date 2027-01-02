# Run "just" to see every command.

service := "minecraft-26-4-1"
bin := "../venv/bin"
export UV_CACHE_DIR := "../uv/cache"
export PYTHONDONTWRITEBYTECODE := "1"

[private]
default:
    @just --list --unsorted

# Install Ansible and the tools (first time only)
setup:
    apt-get install -y ansible-core
    ansible-playbook site.yml --tags tools

# Install the server, or apply changes made in vars/
install *args:
    ansible-playbook site.yml {{args}}

# List newer mod and NeoForge builds; changes nothing
check:
    {{bin}}/check-updates

# Pin newer versions: just update jade spark | --all | --neoforge
update +mods:
    {{bin}}/apply-updates {{mods}}

# Put back the versions from before the last update
undo:
    {{bin}}/apply-updates --undo

# Back up, apply the pinned versions, roll back if the server fails to start
upgrade *args:
    ansible-playbook upgrade.yml {{args}}

# Rebuild the player packs only
pack:
    ansible-playbook site.yml --tags client-pack

# Back up now (stops the server briefly)
backup:
    systemctl start {{service}}-backup.service

# Full-screen dashboard: health, players, live log, restart and backup
ui:
    @{{bin}}/server-dashboard

# Health summary: players, memory, crashes, backup, disk
status:
    @{{bin}}/server-status

# Is it up, and were there any errors in the last 24 hours?
health:
    @{{bin}}/server-status --errors

# Run a server command: just cmd whitelist add NAME, or just cmd for an open console
[positional-arguments]
cmd *command:
    @{{bin}}/server-console "$@"

# Follow the server log
logs:
    journalctl -u {{service}}.service -n 100 -f

# Errors in the log: just errors, or just errors "3 days ago"
errors since="today":
    @just _search {{quote(since)}} '/(ERROR|FATAL)\]'

# Who joined and left
players since="today":
    @just _search {{quote(since)}} '(joined|left) the game$'

# Lag warnings
lag since="today":
    @just _search {{quote(since)}} "Can't keep up"

# Connect the bot to Discord: asks for the webhook, then sends a test message
discord:
    @tools/discord-setup

# Turn on the bot's commands: asks for a bot token, then prints the invite link
discord-bot:
    @tools/discord-setup --bot

# Show or change the bot's time zone: just timezone AEDT | AEST | Australia/Perth
timezone zone="":
    @{{bin}}/set-timezone {{ if zone == "" { "" } else { quote(zone) } }} && ansible-playbook site.yml --tags bot || [ $? -eq 3 ]

# What the Discord bot has posted
bot:
    journalctl -u {{service}}-bot.service -o cat -n 50 -f

# Apply changes to the Discord bot only; does not touch the server
bot-install:
    ansible-playbook site.yml --tags bot

# List backups and the next scheduled one
backups:
    @ls -lh ../backups
    @systemctl list-timers {{service}}-backup.timer --no-pager | head -n 2

# Restart the server; players are warned in the game first. To skip that: just restart now
restart when="warn":
    @[ {{quote(when)}} = now ] || {{bin}}/server-warn "restart"
    systemctl restart {{service}}.service

# Run the same checks as GitHub, except the full install
test:
    ../uv/uv run --locked ruff check .
    ../uv/uv run --locked pytest

[private]
_search since pattern:
    @journalctl -q --no-pager -o short -u {{service}}.service --since {{quote(since)}} | sed -E 's/ [^ ]+ java\[[0-9]+\]: \[[0-9:]+\]//' | grep -E -- {{quote(pattern)}} || echo "Nothing found since "{{quote(since)}}
