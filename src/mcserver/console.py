"""Type commands into the running server: just cmd list, or just cmd for an open console."""
import os, re, stat, sys, threading, time
from . import serverlib as s

FIFO = f'/run/{s.main["service_name"]}/console'
LOG = os.path.join(s.base, 'server/logs/latest.log')
PROMPT = '> '
HEAD = re.compile(r'^\[\S+ ([\d:]{8})\S*\] \[[^\]]*/(\w+)\] \[[^\]]*\]: ')


def pretty(line):
    """Shorten the log's prefix to the time, plus the level if it is not INFO."""
    line = HEAD.sub(lambda h: h[1] + ' ' + ('' if h[2] == 'INFO' else h[2] + ' '), line.rstrip('\r\n'))
    return ''.join(c for c in line if c.isprintable() or c == '\t')


def send(command):
    command = command.strip().removeprefix('/')
    if not command.isprintable() or len(command.encode()) > 4000:   # longer writes could mix with another one
        sys.exit('A command must be one line of normal text')
    try:
        fd = os.open(FIFO, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except PermissionError:
        sys.exit('Only root can use the console')
    except OSError:
        sys.exit("The server is not running, or it has not been restarted since the console was added")
    try:
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            sys.exit(f'{FIFO} is not a console')
        os.write(fd, command.encode() + b'\n')
    finally:
        os.close(fd)


class Log:
    """New lines of the log, also after the server starts a new file."""
    def __init__(self):
        self.f, self.part = None, ''
        self.open()
        if self.f:
            self.f.seek(0, os.SEEK_END)

    def open(self):
        try:
            self.f = open(LOG, encoding='utf-8', errors='replace')
        except OSError:
            self.f = None

    def lines(self):
        out = self.f.read() if self.f else ''
        try:
            if not self.f or os.stat(LOG).st_ino != os.fstat(self.f.fileno()).st_ino:
                self.open()
                out += self.f.read() if self.f else ''
        except OSError:
            pass   # between two files
        *full, self.part = (self.part + out).split('\n')
        return [pretty(x) for x in full]


def stops(command):
    return command.strip().removeprefix('/').split(' ')[0] in ('stop', 'minecraft:stop')


def confirmed():
    print('This turns the server off for everyone until you run: just restart')
    return sys.stdin.isatty() and input('Type yes to turn it off: ').strip().lower() == 'yes'


def once(command, wait=5, quiet=0.7):
    log = Log()
    send(command)
    end, seen = time.monotonic() + wait, False
    while time.monotonic() < end:
        time.sleep(0.1)
        if lines := log.lines():
            print(*lines, sep='\n', flush=True)
            if not seen:
                end = min(end, time.monotonic() + quiet)
            seen = True
    if not seen:
        print('Sent. The server did not reply.')


def interactive():
    import readline
    log, done, asking = Log(), threading.Event(), threading.Event()

    def follow():
        while not done.wait(0.2):
            if not asking.is_set() and (lines := log.lines()):
                print('\r\x1b[K' + '\n'.join(lines) + f'\n{PROMPT}{readline.get_line_buffer()}', end='', flush=True)

    print('Server console. Type a command, such as: list    Leave with Ctrl+D; the server keeps running.')
    threading.Thread(target=follow, daemon=True).start()
    try:
        while True:
            command = input(PROMPT)
            if not command.strip():
                continue
            if stops(command):
                asking.set()
                ok = confirmed()
                asking.clear()
                if not ok:
                    print('Not stopped')
                    continue
            try:
                send(command)
            except SystemExit as e:
                print(e)
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        done.set()


def warn(minutes, why):
    """Count down in the game's chat before a planned restart. Returns at once if nobody is online, or as soon as everyone has left."""
    def people():
        try:
            return s.ping()['players']['online']
        except (OSError, ValueError, KeyError, IndexError):
            return 0
    left = round(minutes * 60)
    steps = sorted({left, *(t for t in (600, 300, 120, 60, 10) if t < left)}, reverse=True)
    for now, then in zip(steps, [*steps[1:], 0], strict=True):
        if not people():
            return
        when = f'{now // 60} minute{"s" * (now != 60)}' if now % 60 == 0 else f'{now} seconds'
        send(f'say The server restarts in {when} ({why}). It should be back a few minutes later.')
        end = time.monotonic() + now - then
        while time.monotonic() < end and people():
            time.sleep(min(5, max(0, end - time.monotonic())))


def warn_cli():
    """server-warn REASON: used before every planned restart. It never stops the restart from going ahead."""
    why = ''.join(c for c in ' '.join(sys.argv[1:]) if c.isprintable())[:100]
    try:
        warn(s.main['restart_warning_minutes'], why or 'planned restart')
    except SystemExit as e:
        print(e)


def cli():
    command = ' '.join(sys.argv[1:])
    if not command.strip():
        if not sys.stdin.isatty():
            sys.exit('Give a command, such as: just cmd list')
        return interactive()
    if stops(command) and not confirmed():
        sys.exit('Not stopped')
    once(command)
