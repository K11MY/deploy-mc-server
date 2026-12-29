"""Server checks shared by server-status and dashboard."""
import json, os, socket, subprocess, time
import modlib as m

main, _ = m.load()
base = main['base_dir']
unit = main['service_name'] + '.service'
backups = main['backup_dir'].replace('{{ base_dir }}', base)
port = main['server_properties']['server-port']
# Errors that are known to do no harm: they are shown, but don't count as a problem.
HARMLESS = ('Parsing error loading recipe create:milling/compat/',)  # optional recipes for other mods


def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()


def show(name, *props):
    out = run('systemctl', 'show', name, *(f'-p{p}' for p in props))
    return dict(line.split('=', 1) for line in out.splitlines() if '=' in line)


def ago(seconds):
    d, h, mi = int(seconds // 86400), int(seconds % 86400 // 3600), int(seconds % 3600 // 60)
    return f'{d}d {h}h' if d else f'{h}h {mi}m' if h else f'{mi}m'


def varint(n):
    out = b''
    while True:
        out += bytes([n & 127 | (128 if n > 127 else 0)])
        n >>= 7
        if not n:
            return out


def ping():
    """Ask the server for its player count, as the multiplayer screen does."""
    with socket.create_connection(('127.0.0.1', port), timeout=5) as s, s.makefile('rb') as f:
        def read():
            n = shift = 0
            while True:
                b = f.read(1)[0]
                n |= (b & 127) << shift
                shift += 7
                if b < 128:
                    return n
        host = b'localhost'
        hello = b'\x00' + varint(0) + varint(len(host)) + host + port.to_bytes(2, 'big') + b'\x01'
        s.sendall(varint(len(hello)) + hello + b'\x01\x00')
        read(), read()
        return json.loads(f.read(read()))
