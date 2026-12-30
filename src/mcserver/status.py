"""One-screen summary of the Minecraft server. Changes nothing; exits 1 if something needs attention.

With --errors, also lists errors and crash reports from the last 24 hours.
With --json FILE, writes the readings to a file for the Discord bot instead.
"""
import collections, json, os, re, shutil, sys, time
from . import dailygames, playerstats
from .serverlib import HARMLESS, ago, backups, base, main, ping, run, show, unit
from .theme import ansi

problems = []
# Colours only when a person is reading: not in pipes, and not if NO_COLOR is set.
COLOUR = sys.stdout.isatty() and 'NO_COLOR' not in os.environ


def paint(colour, text, bold=False):
    return f'{ansi(main.get("dashboard_theme", "mocha"), colour, bold)}{text}\033[0m' if COLOUR else text


def row(label, text, bad=False, warn=False):
    mark = paint('red', '!!', True) if bad else paint('yellow', '--', True) if warn else paint('green', 'ok', True)
    print(f'{mark}  {paint("blue", f"{label:<10}", True)} {paint("red" if bad else "yellow" if warn else "text", text)}')
    if bad:
        problems.append(label)



def voice_chat():
    """Whether voice chat is listening on its port, or None if it is not installed."""
    try:
        with open(os.path.join(base, 'server/config/voicechat/voicechat-server.properties')) as f:
            port = int(re.search(r'^port=(-?\d+)', f.read(), re.M)[1])
    except (OSError, TypeError, ValueError):
        return None
    port = port if port > 0 else main['server_properties']['server-port']   # -1 means the game's own port
    return any(line.split()[3].endswith(f':{port}') for line in run('ss', '-lnuH').splitlines())


def machine():
    out = {'reboot_needed': os.path.exists('/run/reboot-required')}
    with open('/proc/meminfo') as f:
        out['free_memory_gb'] = int(re.search(r'MemAvailable:\s+(\d+)', f.read())[1]) / 2**20
    size = 0
    for folder, _, files in os.walk(os.path.join(base, 'server/world')):
        for name in files:
            try:
                size += os.path.getsize(os.path.join(folder, name))
            except OSError:   # the game replaces files while it saves
                pass
    out['world_gb'] = size / 2**30
    return out


def write_json(path):
    s = show(unit, 'ActiveState', 'NRestarts', 'InvocationID', 'ActiveEnterTimestampMonotonic', 'MemoryCurrent')
    state = s.get('ActiveState', 'unknown')
    if state == 'inactive' and show(main['service_name'] + '-backup.service', 'ActiveState').get('ActiveState') == 'activating':
        state = 'backup'
    out = {'time': time.time(), 'state': state, 'answers': False, 'players': 0, 'lag': 0,
           'uptime': time.clock_gettime(time.CLOCK_MONOTONIC) - int(s.get('ActiveEnterTimestampMonotonic') or 0) / 1e6}
    if state == 'active':
        try:
            p = ping()['players']
            out.update(players=p['online'], max_players=p['max'], answers=True)
        except (OSError, ValueError, KeyError, IndexError):
            pass
        out['lag'] = run('journalctl', '-q', '-o', 'cat', f'_SYSTEMD_INVOCATION_ID={s["InvocationID"]}').count("Can't keep up")
    out['crash_restarts'] = int(s.get('NRestarts') or 0)
    w = main['service_name'] + '-watchdog'
    out['watchdog_on'] = show(w + '.timer', 'ActiveState').get('ActiveState') == 'active'
    out['watchdog_restarts'] = run('journalctl', '-q', '-o', 'cat', '-u', w + '.service', '--since', '24 hours ago').count('RESTARTING')
    files = sorted(f for f in (os.listdir(backups) if os.path.isdir(backups) else []) if f.endswith('.tar.gz'))
    out['backup'] = (files and {'age': time.time() - os.path.getmtime(os.path.join(backups, files[-1])),
                               'result': show(main['service_name'] + '-backup.service', 'Result').get('Result')}) or None
    reports = os.path.join(base, 'server', 'crash-reports')
    out['crash_report'] = max(os.listdir(reports), default=None) if os.path.isdir(reports) else None
    out['disks'] = []
    for name, folder in (('The system disk', '/'), ('The Minecraft disk', base)):
        d = shutil.disk_usage(folder)
        out['disks'].append({'name': name, 'percent': 100 * d.used / (d.used + d.free), 'free_gb': d.free / 2**30})
    out['memory_gb'] = int(s['MemoryCurrent']) / 2**30 if s.get('MemoryCurrent', '').isdigit() else 0
    out['voice'] = voice_chat() if out['answers'] else None
    out.update(machine())
    out['version'] = f'{main["minecraft_version"]}, NeoForge {main["neoforge_version"]}'
    try:
        with open(path) as f:
            before = json.load(f).get('people', {})
    except (OSError, ValueError):
        before = {}
    try:   # alerts must keep working even if the statistics cannot be read
        out['people'] = playerstats.people(os.path.join(base, 'server'), path + '.titles', before)
    except Exception as e:
        print(f'Could not read the player statistics: {e!r}', file=sys.stderr)
        out['people'] = before
    with open(path + '.new', 'w') as f:
        json.dump(out, f)
    os.chmod(path + '.new', 0o644)
    os.replace(path + '.new', path)
    dailygames.make(os.path.join(base, 'server'), os.path.dirname(path), main.get('bot_timezone', 'UTC'))


def cli():
    if '--json' in sys.argv[1:-1]:
        write_json(sys.argv[sys.argv.index('--json') + 1])
        sys.exit()
    s = show(unit, 'ActiveState', 'SubState', 'NRestarts', 'MemoryCurrent', 'InvocationID', 'ActiveEnterTimestampMonotonic')
    active = s.get('ActiveState') == 'active'
    if active:
        up = time.clock_gettime(time.CLOCK_MONOTONIC) - int(s['ActiveEnterTimestampMonotonic']) / 1e6
        row('Service', f'running for {ago(up)}')
    else:
        row('Service', f'{s.get("ActiveState")} ({s.get("SubState")})', True)
    if active:
        try:
            r = ping()
            names = ', '.join(p['name'] for p in r['players'].get('sample', []))
            row('Players', f'{r["players"]["online"]} of {r["players"]["max"]} online' + (f': {names}' if names else ''))
            row('Version', f'{r["version"]["name"]}, NeoForge {main["neoforge_version"]}')
        except (OSError, ValueError, KeyError, IndexError) as e:
            row('Players', f'the server is not answering on port {main["server_properties"]["server-port"]} (still starting?): {e!r}', True)
        row('Memory', f'{int(s["MemoryCurrent"]) / 2**30:.1f} GB used (Java limit {main["java_xmx"]})')
        log = run('journalctl', '-q', '-o', 'cat', f'_SYSTEMD_INVOCATION_ID={s["InvocationID"]}')
        lag = log.count("Can't keep up")
        row('Lag', f'{lag} warnings since the server started', warn=lag > 0)
    crashes = int(s.get('NRestarts') or 0)
    row('Crashes', f'{crashes} automatic restarts', crashes > 0)

    w = main['service_name'] + '-watchdog'
    restarts = run('journalctl', '-q', '-o', 'cat', '-u', w + '.service', '--since', '24 hours ago').count('RESTARTING')
    on = show(w + '.timer', 'ActiveState').get('ActiveState') == 'active'
    row('Watchdog', f'{"on" if on else "OFF"}, {restarts} restarts in the last 24 hours', not on or restarts > 0)

    files = sorted(f for f in (os.listdir(backups) if os.path.isdir(backups) else []) if f.endswith('.tar.gz'))
    result = show(main['service_name'] + '-backup.service', 'Result').get('Result')
    if files:
        last = os.stat(os.path.join(backups, files[-1]))
        age = time.time() - last.st_mtime
        row('Backup', f'{ago(age)} ago, {last.st_size / 2**20:.1f} MB, {len(files)} kept, last run: {result}',
            age > 26 * 3600 or result != 'success')
    else:
        row('Backup', 'none found (needs root to read the folder)', True)
    for label, path in (('Disk /', '/'), ('Disk MC', base)):
        d = shutil.disk_usage(path)
        pct = 100 * d.used / (d.used + d.free)
        row(label, f'{pct:.0f}% full, {d.free / 2**30:.1f} GB free', pct >= 90 or d.free < 2**30, warn=pct >= 80)

    if '--errors' in sys.argv[1:]:
        seen = collections.Counter()
        for line in run('journalctl', '-q', '-o', 'cat', '-u', unit, '--since', '24 hours ago').splitlines():
            hit = re.match(r'(?:\[[^]]*\] )?\[[^]]*/(ERROR|FATAL)\] (.*)', line)
            if hit:
                seen[hit[1] + ' ' + hit[2]] += 1
        folder = os.path.join(base, 'server', 'crash-reports')
        crashed = [f for f in sorted(os.listdir(folder)) if time.time() - os.path.getmtime(os.path.join(folder, f)) < 86400] \
            if os.path.isdir(folder) else []
        real = {k: n for k, n in seen.items() if not any(h in k for h in HARMLESS)}
        print('\n' + paint('mauve', 'Last 24 hours', True))
        row('Errors', f'{sum(real.values())} ({len(real)} different)', bool(real))
        for k, n in collections.Counter(real).most_common(15):
            print(f'      {n}x {k[:180]}')
        if len(real) > 15:
            print(f'      ...and {len(real) - 15} more: see just errors')
        if len(seen) > len(real):
            print(f'      ({sum(seen.values()) - sum(real.values())} known harmless, not counted)')
        row('Reports', f'{len(crashed)} crash reports', bool(crashed))
        for f in crashed[-5:]:
            print(f'      {os.path.join(folder, f)}')

    print('\n' + (paint('red', 'Needs attention: ' + ', '.join(problems), True) if problems else paint('green', 'All good', True)))
    sys.exit(bool(problems))


if __name__ == '__main__':
    cli()
