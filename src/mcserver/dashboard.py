"""Full-screen dashboard for the Minecraft server. Run it with: just ui"""
import collections, curses, locale, os, re, shutil, signal, subprocess, sys, threading, time
from .serverlib import HARMLESS, ago, backups, base, main, ping, run, show, unit
from .theme import BASIC, THEMES, nearest, rgb

NAME = main['service_name']
GRACE = main.get('watchdog_grace_seconds', 300)
FILTERS = ('all', 'problems', 'players', 'chat')
KEYS = (('r', 'restart'), ('s', 'on/off'), ('b', 'backup'), ('u', 'updates'), ('f', 'filter'), ('t', 'theme'), ('↑↓', 'scroll'), ('q', 'quit'))
BLOCKS = ' ▁▂▃▄▅▆▇█'
Line = collections.namedtuple('Line', 'time level kind text')


class State:
    """Everything on screen. Background threads fill it; the main thread draws it."""
    def __init__(self):
        self.service, self.cpu, self.host_cpu = {}, 0.0, 0.0
        self.cpu_history = collections.deque([0.0] * 400, maxlen=400)
        self.memory = self.memory_total = self.memory_free = 0
        self.ping = self.ping_error = self.latency = None
        self.backup, self.watchdog, self.disks = {}, {}, []
        self.log = collections.deque(maxlen=5000)
        self.busy = self.message = ''
        self.message_at = 0
        self.message_bad = False
        self.popup = None


st = State()
stop = threading.Event()


def every(seconds, work):
    def loop():
        while not stop.is_set():
            try:
                work()
            except Exception as e:  # one failed reading must not close the dashboard
                say(f'{work.__name__}: {e!r}', bad=True)
            stop.wait(seconds)
    threading.Thread(target=loop, daemon=True).start()


def say(text, bad=False):
    st.message, st.message_at, st.message_bad = text, time.time(), bad


def uptime():
    started = int(st.service.get('ActiveEnterTimestampMonotonic') or 0) / 1e6
    return time.clock_gettime(time.CLOCK_MONOTONIC) - started


# ---- Readings ----
last = {}


def read_system():
    s = show(unit, 'ActiveState', 'SubState', 'NRestarts', 'MemoryCurrent', 'CPUUsageNSec', 'InvocationID', 'ActiveEnterTimestampMonotonic')
    now = time.monotonic()
    with open('/proc/stat') as f:
        ticks = [int(x) for x in f.readline().split()[1:9]]
    host = (sum(ticks), ticks[3] + ticks[4])
    used = int(s['CPUUsageNSec']) if s.get('CPUUsageNSec', '').isdigit() else 0
    if last:
        seconds = now - last['now']
        same = last['id'] == s.get('InvocationID')
        st.cpu = min(100.0, max(0.0, (used - last['used']) / 1e7 / seconds / os.cpu_count())) if same else 0.0
        total = host[0] - last['host'][0]
        st.host_cpu = 100 * (1 - (host[1] - last['host'][1]) / total) if total else 0.0
        st.cpu_history.append(st.cpu)
    last.update(now=now, used=used, host=host, id=s.get('InvocationID'))
    with open('/proc/meminfo') as f:
        mem = {k: int(v.split()[0]) * 1024 for k, v in (line.split(':') for line in f)}
    st.memory_total, st.memory_free = mem['MemTotal'], mem['MemAvailable']
    st.memory = int(s['MemoryCurrent']) if s.get('MemoryCurrent', '').isdigit() else 0
    st.service = s


def read_players():
    if st.service.get('ActiveState', 'active') != 'active':
        st.ping = st.ping_error = None
        return
    began = time.monotonic()
    try:
        st.ping, st.ping_error = ping(), None
        st.latency = (time.monotonic() - began) * 1000
    except (OSError, ValueError, KeyError, IndexError) as e:
        st.ping, st.ping_error = None, repr(e)


def read_slow():
    files = sorted(f for f in (os.listdir(backups) if os.path.isdir(backups) else []) if f.endswith('.tar.gz'))
    b = {'count': len(files), 'result': show(NAME + '-backup.service', 'Result').get('Result')}
    if files:
        info = os.stat(os.path.join(backups, files[-1]))
        b.update(age=time.time() - info.st_mtime, size=info.st_size)
    st.backup = b
    log = run('journalctl', '-q', '-o', 'cat', '-u', NAME + '-watchdog.service', '--since', '24 hours ago')
    st.watchdog = {'on': show(NAME + '-watchdog.timer', 'ActiveState').get('ActiveState') == 'active', 'restarts': log.count('RESTARTING')}
    disks = []
    for label, path in (('Disk /', '/'), ('Disk MC', base)):
        d = shutil.disk_usage(path)
        disks.append((label, 100 * d.used / (d.used + d.free), d.free))
    st.disks = disks


def parse(raw):
    """Turn a journal line into a Line, or None if it isn't worth showing."""
    p = re.match(r'\w+ +\d+ ([\d:]+) \S+ ([^\s\[]+)(?:\[\d+\])?: (.*)', raw)
    if not p:
        return None
    when, program, text = p.groups()
    text = re.sub(r'(\d{1,3}\.){3}\d{1,3}(:\d+)?', '<ip>', text) if '/<' not in text and re.search(r'\[/\d', text) else text
    text = re.sub(r'[\x00-\x1f\x7f]', ' ', text)
    if program == 'systemd':
        if '-watchdog.' in text or 'Consumed' in text or 'Deactivated' in text:
            return None
        return Line(when, 'SYS', 'system', text)
    g = re.match(r'\[[\d:]+\] \[[^\]]*/(\w+)\] \[[^\]]*\]: (.*)', text)
    if not g:
        kind = 'problem' if re.match(r'RESTARTING|No answer', text) else 'detail'
        return Line(when, '', kind, text)
    level, text = g.groups()
    if any(h in text for h in HARMLESS) or 'refmap' in text:
        kind = 'detail'
    elif level in ('ERROR', 'FATAL') or "Can't keep up" in text:
        kind = 'problem'
    elif re.search(r'(joined|left) the game$', text):
        kind = 'player'
    elif re.match(r'System chat: |<\w+> |\[Not Secure\] <', text):
        kind = 'chat'
    else:
        kind = 'warning' if level == 'WARN' else 'info'
    return Line(when, level, kind, text.removeprefix('System chat: '))


def follow_log():
    while not stop.is_set():
        p = subprocess.Popen(['journalctl', '-q', '-f', '-n', '1000', '-o', 'short', '-u', unit, '-u', NAME + '-backup.service', '-u', NAME + '-watchdog.service'],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors='replace')
        follow_log.process = p
        st.log.clear()
        for raw in p.stdout:
            line = parse(raw)
            if line:
                st.log.append(line)
        stop.wait(2)


# ---- Actions ----
def action(label, *cmd, popup=False):
    if st.busy:
        return say(f'Still busy: {st.busy}', bad=True)
    st.busy = label

    def work():
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            out = (r.stdout + r.stderr).strip()
            if popup:
                st.popup = (label, out.splitlines())
            elif r.returncode:
                say(f'{label} failed: {out.splitlines()[-1] if out else r.returncode}', bad=True)
            else:
                say(f'{label}: done')
            read_slow()
        except Exception as e:
            say(f'{label} failed: {e!r}', bad=True)
        finally:
            st.busy = ''
    threading.Thread(target=work, daemon=True).start()


def confirm_text(key):
    """The question to ask and the action to run for a key."""
    online = st.ping['players']['online'] if st.ping else 0
    kick = f' {online} player{"s" if online != 1 else ""} will be disconnected.' if online else ''
    if key == 'r':
        return f'Restart the server?{kick}', ('Restart', 'systemctl', 'restart', unit)
    if key == 'b':
        return f'Back up now? The server stops briefly.{kick}', ('Backup', 'systemctl', 'start', NAME + '-backup.service')
    if st.service.get('ActiveState') in ('active', 'activating'):
        return f'Stop the server? It stays off until you start it.{kick}', ('Stop', 'systemctl', 'stop', unit)
    return 'Start the server?', ('Start', 'systemctl', 'start', unit)


# ---- Drawing ----
def setup_colours(theme):
    curses.start_color()
    many = curses.COLORS >= 256
    codes = nearest(theme) if many else BASIC
    if many and curses.can_change_color():
        # Set the exact shades. A terminal that ignores this still shows the closest standard ones.
        for name, code in codes.items():
            curses.init_color(code, *(-(-v * 1000 // 255) for v in rgb(theme, name)))
    colours = {}
    for n, name in enumerate(codes, 1):
        curses.init_pair(n, codes[name], codes['base'])
        colours[name] = curses.color_pair(n) | (curses.A_DIM if name in ('grey', 'faint') and not many else 0)
    return colours


def level_colour(pct):
    return 'red' if pct >= 90 else 'yellow' if pct >= 70 else 'green'


class Screen:
    def __init__(self, win):
        self.win = win
        self.use(main.get('dashboard_theme', 'mocha'))

    def use(self, theme):
        self.theme, self.c = theme, setup_colours(theme)
        self.win.bkgd(' ', self.c['text'])
        self.win.clear()

    def put(self, y, x, text, colour='text', attr=0, width=None):
        h, w = self.win.getmaxyx()
        room = w - x - (1 if y == h - 1 else 0)
        room = room if width is None else min(room, width)
        if 0 <= y < h and x >= 0 and room > 0:
            text = text if len(text) <= room else text[:max(0, room - 1)] + '…'
            try:
                self.win.addstr(y, x, text, self.c[colour] | attr)
            except curses.error:
                pass

    def box(self, y, x, h, w, title, colour):
        self.put(y, x, '╭' + '─' * (w - 2) + '╮', colour)
        for i in range(1, h - 1):
            self.put(y + i, x, '│', colour)
            self.put(y + i, x + w - 1, '│', colour)
        self.put(y + h - 1, x, '╰' + '─' * (w - 2) + '╯', colour)
        self.put(y, x + 2, f' {title} ', 'lavender', curses.A_BOLD)

    def meter(self, y, x, w, pct, colour=None):
        full = round(w * min(100, max(0, pct)) / 100)
        self.put(y, x, '■' * full, colour or level_colour(pct))
        self.put(y, x + full, '■' * (w - full), 'faint')

    def graph(self, y, x, h, w, values):
        """A column chart from 0 to 100%, newest on the right."""
        values = list(values)[-w:]
        for i, v in enumerate(values):
            eighths = max(1, round(v / 100 * h * 8))
            for r in range(h):
                n = min(8, max(0, eighths - r * 8))
                if n:
                    self.put(y + h - 1 - r, x + w - len(values) + i, BLOCKS[n], level_colour(v))


def server_state():
    state = st.service.get('ActiveState')
    if st.busy == 'Backup' or show_backup_running():
        return 'BACKING UP', 'teal'
    if state == 'active':
        if st.ping:
            return 'RUNNING', 'green'
        if st.ping_error is None or uptime() < GRACE:
            return 'STARTING', 'yellow'
        return 'NOT ANSWERING', 'red'
    return {'activating': ('STARTING', 'yellow'), 'deactivating': ('STOPPING', 'yellow'), 'failed': ('CRASHED', 'red'),
            'inactive': ('STOPPED', 'red')}.get(state, ('CHECKING', 'grey'))


def show_backup_running():
    recent = [n for n in list(st.log)[-30:] if n.kind == 'system' and 'Back up' in n.text]
    return bool(recent) and recent[-1].text.startswith('Starting')


def health_rows():
    if st.service.get('ActiveState') == 'active' and st.ping:
        slow = st.latency and st.latency > 1000
        yield 'Answers', f'in {st.latency:.0f} ms', 'yellow' if slow else 'green'
    else:
        yield 'Answers', 'no', 'yellow' if server_state()[0] in ('STARTING', 'BACKING UP') else 'red'
    marks = [i for i, n in enumerate(st.log) if n.kind == 'system' and n.text.startswith('Started') and 'NeoForge' in n.text]
    run_log = list(st.log)[marks[-1] if marks else 0:]
    lag = sum("Can't keep up" in n.text for n in run_log)
    errors = sum(n.kind == 'problem' and "Can't keep up" not in n.text for n in run_log)
    yield 'Errors', f'{errors} since start', 'red' if errors else 'green'
    yield 'Lag', f'{lag} warnings', 'yellow' if lag else 'green'
    crashes = int(st.service.get('NRestarts') or 0) + st.watchdog.get('restarts', 0)
    yield 'Crashes', f'{crashes} auto restarts', 'red' if crashes else 'green'
    if st.watchdog:
        yield 'Watchdog', 'on' if st.watchdog['on'] else 'OFF', 'green' if st.watchdog['on'] else 'red'
    if st.backup.get('count'):
        b = st.backup
        bad = b['age'] > 26 * 3600 or b['result'] != 'success'
        yield 'Backup', f'{ago(b["age"])} ago, {b["size"] / 2**20:.0f} MB, {b["count"]} kept', 'red' if bad else 'green'
    elif st.backup:
        yield 'Backup', 'none found', 'red'


def wanted(line, which):
    return which == 'all' or line.kind in {'problems': ('problem', 'warning'), 'players': ('player',), 'chat': ('chat', 'player')}[which]


LOG_COLOURS = {'problem': 'red', 'warning': 'yellow', 'player': 'green', 'chat': 'teal', 'system': 'mauve', 'detail': 'grey', 'info': 'text'}


def draw(s, which, scroll, question):
    h, w = s.win.getmaxyx()
    s.win.erase()
    if h < 20 or w < 70:
        s.put(0, 0, f'Please make the window bigger: {w}x{h}, needs 70x20', 'yellow')
        return s.win.refresh()
    bold = curses.A_BOLD
    label, colour = server_state()
    s.put(0, 1, 'MINECRAFT', 'green', bold)
    s.put(0, 11, main['minecraft_version'], 'text', bold)
    s.put(0, 19, f'● {label}', colour, bold)
    if st.service.get('ActiveState') == 'active':
        s.put(0, 22 + len(label), f'up {ago(uptime())}', 'grey')
    right = f'NeoForge {main["neoforge_version"]}  {time.strftime("%H:%M:%S %Z")}'
    s.put(0, w - len(right) - 1, right, 'grey')

    top, left = 11, max(32, w * 2 // 5)
    # Performance
    s.box(1, 0, top, left, 'performance', 'blue')
    s.graph(2, 2, 4, left - 4, st.cpu_history)
    total = st.memory_total or 1
    rows = [('CPU MC', st.cpu, f'{st.cpu:4.0f}%', None), ('CPU all', st.host_cpu, f'{st.host_cpu:4.0f}%', None),
            ('Mem MC', 100 * st.memory / total, f'{st.memory / 2**30:.1f} GB', None),
            ('Mem all', 100 * (1 - st.memory_free / total), f'{(total - st.memory_free) / 2**30:.1f}/{total / 2**30:.0f} GB', None)]
    for i, (name, pct, text, colour) in enumerate(rows):
        s.put(6 + i, 2, name, 'grey')
        s.meter(6 + i, 11, max(4, left - 25), pct, colour)
        s.put(6 + i, left - 12, text, 'text', bold, 10)
    disk = '  '.join(f'{name} {pct:.0f}%' for name, pct, _ in st.disks)
    worst = max((pct for _, pct, _ in st.disks), default=0)
    s.put(10, 2, disk, 'red' if worst >= 90 else 'yellow' if worst >= 80 else 'green', 0, left - 4)

    # Health
    split = max(18, (w - left) // 3)
    hw = w - left - split
    s.box(1, left, top, hw, 'health', 'green')
    for i, (name, text, colour) in enumerate(list(health_rows())[:top - 2]):
        s.put(2 + i, left + 2, '●', colour)
        s.put(2 + i, left + 4, name, 'grey')
        s.put(2 + i, left + 13, text, 'text' if colour == 'green' else colour, 0, hw - 15)

    # Players
    x = left + hw
    players = st.ping['players'] if st.ping else {'online': 0, 'max': 0}
    s.box(1, x, top, split, f'players {players["online"]}/{players["max"]}', 'mauve')
    names = [p['name'] for p in players.get('sample', [])]
    for i, name in enumerate(names[:top - 2]):
        s.put(2 + i, x + 2, '● ', 'green')
        s.put(2 + i, x + 4, name, 'text', bold, split - 6)
    if not names:
        s.put(2, x + 2, 'nobody online', 'grey', 0, split - 4)

    # Log, or a popup such as the update list
    y, lh = top + 1, h - top - 3
    if st.popup:
        title, lines = st.popup
        s.box(y, 0, lh, w, f'{title}, press any key to close', 'yellow')
        for i, text in enumerate(lines[:lh - 2]):
            s.put(y + 1 + i, 2, text, 'text', 0, w - 4)
    else:
        lines = [n for n in list(st.log) if wanted(n, which)]
        scroll = min(scroll, max(0, len(lines) - (lh - 2)))
        s.box(y, 0, lh, w, f'log: {which}' + (f' ({scroll} lines back)' if scroll else ''), 'teal')
        end = len(lines) - scroll
        for i, n in enumerate(lines[max(0, end - (lh - 2)):end]):
            s.put(y + 1 + i, 2, n.time, 'grey')
            s.put(y + 1 + i, 11, n.level, LOG_COLOURS[n.kind], bold)
            s.put(y + 1 + i, 17, n.text, LOG_COLOURS[n.kind], 0, w - 19)
        if not lines:
            s.put(y + 1, 2, 'nothing to show', 'grey')

    # Bottom lines: a question, progress or the last result, then the keys
    if question:
        s.put(h - 2, 1, question, 'yellow', bold)
        s.put(h - 1, 1, 'y', 'yellow', bold)
        s.put(h - 1, 3, 'yes    any other key: no', 'grey')
    else:
        if st.busy:
            s.put(h - 2, 1, f'{"|/-" [int(time.time() * 4) % 3]} {st.busy}...', 'yellow', bold)
        elif st.message and time.time() - st.message_at < 15:
            s.put(h - 2, 1, st.message, 'red' if st.message_bad else 'green', bold)
        x = 1
        for key, name in KEYS:
            s.put(h - 1, x, key, 'peach', bold)
            s.put(h - 1, x + len(key) + 1, name, 'grey')
            x += len(key) + len(name) + 3
    s.win.refresh()
    return scroll


def ui(win):
    curses.curs_set(0)
    win.timeout(250)
    s = Screen(win)
    which, scroll, pending = 0, 0, None
    while True:
        drawn = draw(s, FILTERS[which], scroll, pending and pending[0])
        scroll = scroll if drawn is None else drawn
        key = win.getch()
        if key in (-1, curses.KEY_RESIZE):
            continue
        char = chr(key).lower() if 0 <= key < 256 else ''
        page = max(1, win.getmaxyx()[0] - 16)
        if pending:
            if char == 'y':
                action(*pending[1])
            pending = None
        elif st.popup:
            st.popup = None
        elif char == 'q':
            return
        elif char in ('r', 's', 'b'):
            if st.busy:
                say(f'Still busy: {st.busy}', bad=True)
            elif os.geteuid():
                say('Run this as root to control the server', bad=True)
            else:
                pending = confirm_text(char)
        elif char == 'u':
            action('Updates', sys.executable, '-m', 'mcserver.check_updates', popup=True)
        elif char == 'f':
            which, scroll = (which + 1) % len(FILTERS), 0
        elif char == 't':
            names = list(THEMES)
            s.use(names[(names.index(s.theme) + 1) % len(names)])
            say(f'Theme: Catppuccin {s.theme.title()}')
        elif key == curses.KEY_UP:
            scroll += 1
        elif key == curses.KEY_DOWN:
            scroll = max(0, scroll - 1)
        elif key == curses.KEY_PPAGE:
            scroll += page
        elif key == curses.KEY_NPAGE:
            scroll = max(0, scroll - page)
        elif key == curses.KEY_END:
            scroll = 0


def cli():
    if not sys.stdout.isatty() or not sys.stdin.isatty():
        sys.exit('This needs a terminal. For plain text use: just status')
    if 'utf' not in locale.nl_langinfo(locale.CODESET).lower():
        os.environ['LC_ALL'] = 'C.UTF-8'
    locale.setlocale(locale.LC_ALL, '')
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    every(1, read_system)
    every(5, read_players)
    every(30, read_slow)
    threading.Thread(target=follow_log, daemon=True).start()
    try:
        curses.wrapper(ui)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if getattr(follow_log, 'process', None):
            follow_log.process.terminate()
    if st.busy and st.busy != 'Updates':
        print(f'{st.busy} is still running in the background; check with: just status')


if __name__ == '__main__':
    cli()
