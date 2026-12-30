"""Installs the server-only mod updates that the bot's owner chose on Discord. A systemd unit starts it when the bot leaves a request.

  bot-update BOT_FOLDER

The request comes from the bot's container, so nothing in it is trusted: it can only name server-only mods that already have a known
update. Versions, addresses and checksums come from Modrinth and vars/, as with "just update". The result is written for the bot to send.
"""
import json, os, subprocess, sys, time
from . import modlib as m


class Refused(Exception):
    """Nothing was changed; the text says why."""


def write(path, data):
    with open(path + '.new', 'w') as f:
        json.dump(data, f)
    os.chmod(path + '.new', 0o644)
    os.replace(path + '.new', path)


def take(path):
    """Read the request and remove it. The bot owns that folder, so a link or a pipe there must not be followed."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as f:
            data = f.read(5000)
    except OSError:
        data = b''
    os.unlink(path)
    try:
        names = json.loads(data)
    except ValueError:
        names = None
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        raise Refused('The request could not be read.')
    return sorted(set(names))


def run(*cmd, log=None):
    r = subprocess.run(cmd, cwd=m.ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    if log:
        with open(log, 'a') as f:
            f.write(f'$ {" ".join(cmd)}\n{r.stdout}\n')
    return r.returncode, r.stdout


def tool(name):
    return os.path.join(os.path.dirname(sys.executable), name)


def update(folder):
    status, log = os.path.join(folder, 'status'), os.path.join(folder, 'last-update.log')
    names = take(os.path.join(folder, 'state', 'update'))
    main, mods = m.load()
    installed = os.path.join(os.path.dirname(folder), 'server', 'mods')
    server_only = {x['name'] for x in mods if x['side'] == 'server'}
    try:
        with open(os.path.join(status, 'updates.json')) as f:
            known = {u['name'] for u in json.load(f)['mods']}
    except (OSError, ValueError, KeyError):
        known = set()
    if set(names) - (server_only & known):
        raise Refused('It asked for something that is not a server-only mod with an update.')
    if run('systemctl', 'show', '-p', 'ActiveState', '--value', main['service_name'] + '-backup.service')[1].strip() == 'activating':
        raise Refused('A backup is running. Try again in a few minutes.')
    # Otherwise this would also install changes that someone is still preparing
    if any(x['side'] != 'client' and not os.path.exists(os.path.join(installed, x['file'])) for x in mods) \
            or not os.path.isdir(os.path.join(os.path.dirname(installed), 'libraries/net/neoforged/neoforge', main['neoforge_version'])):
        raise Refused('Other changes in vars/ are waiting to be installed. Run `just upgrade` on the server first.')

    write(os.path.join(status, 'update-result.json'), {'time': time.time(), 'state': 'running', 'text': ''})
    with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f:
        f.write(time.strftime('%F %T\n'))
    old = {x['name']: x for x in mods}
    run(tool('apply-updates'), *names, log=log)
    new = {x['name']: x for x in m.load()[1]}
    changed = [n for n in names if new[n]['file'] != old[n]['file']]
    left = [n for n in names if n not in changed]
    if not changed:
        raise Refused('No newer version could be used. The reason is in `bot/last-update.log` on the server.')
    code, _ = run('ansible-playbook', 'upgrade.yml', log=log)
    lines = [f'- {n}: {old[n]["version"]} → {new[n]["version"]}' for n in changed]
    if left:
        lines.append('Not updated: ' + ', '.join(left) + '. The reason is in `bot/last-update.log` on the server.')
    if all(os.path.exists(os.path.join(installed, new[n]['file'])) for n in changed):
        run(tool('check-updates'), '--json', os.path.join(status, 'updates.json'), log=log)
        if code:
            lines.append('A later step failed; see `bot/last-update.log` on the server.')
        return 'ok' if not code else 'partly', '\n'.join(lines)
    run(tool('apply-updates'), '--undo', log=log)
    running = run('systemctl', 'is-active', main['service_name'] + '.service')[1].strip() == 'active'
    return 'failed', '\n'.join(lines) + '\nThe old versions were put back' + (' and the server is running.' if running else ', but **the server is not running**.') \
        + ' The reason is in `bot/last-update.log` on the server.'


def cli():
    folder = os.path.abspath(sys.argv[1])
    try:
        state, text = update(folder)
    except Refused as e:
        state, text = 'refused', str(e)
    except Exception as e:
        state, text = 'failed', f'It stopped unexpectedly ({type(e).__name__}). Check the server.'
    write(os.path.join(folder, 'status', 'update-result.json'), {'time': time.time(), 'state': state, 'text': text})
    print(f'{state}: {text}')


if __name__ == '__main__':
    cli()
