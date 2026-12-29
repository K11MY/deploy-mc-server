import gzip, io, json, struct, sys, zlib
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent


# ---- A tiny writer for Minecraft's data format, so tests can build a world ----
def _payload(v):
    if isinstance(v, bool):
        return 1, struct.pack('>b', v)
    if isinstance(v, int):
        return 3, struct.pack('>i', v)
    if isinstance(v, str):
        return 8, struct.pack('>H', len(v.encode())) + v.encode()
    if isinstance(v, tuple):   # an array of longs
        return 12, struct.pack(f'>i{len(v)}q', len(v), *(x - 2**64 if x >= 2**63 else x for x in v))
    if isinstance(v, list):
        kinds = {_payload(x)[0] for x in v} or {0}
        assert len(kinds) == 1
        return 9, struct.pack('>bi', kinds.pop(), len(v)) + b''.join(_payload(x)[1] for x in v)
    out = io.BytesIO()
    for name, x in v.items():
        kind, body = _payload(x)
        out.write(struct.pack('>bH', kind, len(name.encode())) + name.encode() + body)
    return 10, out.getvalue() + b'\0'


def to_nbt(v):
    kind, body = _payload(v)
    return struct.pack('>bH', kind, 0) + body


def pack(values, bits):
    per, out = 64 // bits, []
    for i in range(0, len(values), per):
        out.append(sum(v << (n * bits) for n, v in enumerate(values[i:i + per])))
    return tuple(out)


def make_chunk(x, z, block_at, height=70, wrap=False):
    """A flat chunk; block_at(x, z) names the top block of each column."""
    tops = [block_at(x * 16 + i % 16, z * 16 + i // 16) for i in range(256)]
    palette = sorted({'minecraft:air', *tops})
    cells = [palette.index('minecraft:air')] * 4096
    for i, name in enumerate(tops):
        cells[(height & 15) * 256 + i] = palette.index(name)
    entry = (lambda n: {'': n}) if wrap else (lambda n: {'id': n, 'properties': {}})
    bits = max(4, (len(palette) - 1).bit_length())
    return {'xPos': x, 'zPos': z, 'yPos': -4, 'Status': 'minecraft:full', 'Heightmaps': {'WORLD_SURFACE': pack([height + 64 + 1] * 256, 9)},
            'sections': [{'Y': height >> 4, 'block_states': {'palette': [entry(n) for n in palette], 'data': pack(cells, bits)}}]}


def write_region(folder, chunks):
    """Write chunks (all in one region) as a real .mca file."""
    folder.mkdir(parents=True, exist_ok=True)
    rx, rz = chunks[0]['xPos'] >> 5, chunks[0]['zPos'] >> 5
    table, body = bytearray(8192), b''
    for c in chunks:
        raw = zlib.compress(to_nbt(c))
        raw = struct.pack('>IB', len(raw) + 1, 2) + raw
        raw += b'\0' * (-len(raw) % 4096)
        at = ((c['zPos'] & 31) * 32 + (c['xPos'] & 31)) * 4
        table[at:at + 4] = (2 + len(body) // 4096).to_bytes(3, 'big') + bytes([len(raw) // 4096])
        body += raw
    (folder / f'r.{rx}.{rz}.mca').write_bytes(bytes(table) + body)


def terrain(x, z):
    return ['minecraft:water', 'minecraft:grass_block', 'minecraft:sand', 'biomesoplenty:fir_leaves', 'minecraft:stone'][(x // 24 + z // 40) % 5]


@pytest.fixture(scope='session')
def server(tmp_path_factory):
    """A small but complete server folder: one explored region, and three players."""
    s = tmp_path_factory.mktemp('server')
    write_region(s / 'world/dimensions/minecraft/overworld/region', [make_chunk(x, z, terrain, wrap=x % 2 == 0) for x in range(24) for z in range(24)])
    (s / 'world/level.dat').write_bytes(gzip.compress(to_nbt({'Data': {'spawn': {'pos': [8, 70, -16]}}})))
    stats, won = s / 'world/players/stats', s / 'world/players/advancements'
    stats.mkdir(parents=True)
    won.mkdir()
    people = {'u1': ('Alex', 72000, 7), 'u2': ('Bo_b', 36000, 0), 'u3': ('Cy', 14000, 2), 'u4': ('Visitor', 600, 0)}
    (s / 'usercache.json').write_text(json.dumps([{'uuid': u, 'name': n} for u, (n, _, _) in people.items()]))
    for u, (_, ticks, deaths) in people.items():
        custom = {'minecraft:play_time': ticks, 'minecraft:deaths': deaths, 'minecraft:jump': 10, 'minecraft:walk_one_cm': 150000, 'minecraft:fall_one_cm': 9900, 'minecraft:open_chest': 1}
        (stats / f'{u}.json').write_text(json.dumps({'stats': {'minecraft:custom': custom, 'minecraft:mined': {'minecraft:stone': 5, 'create:zinc_ore': 9},
                                                              'minecraft:picked_up': {f'minecraft:thing_{n}': 5 + n + ticks // 6000 * (n % 4) for n in range(12)}}}))
    (won / 'u1.json').write_text(json.dumps({
        'minecraft:story/mine_stone': {'done': True, 'criteria': {'x': '2026-12-29 12:18:22 +0000'}}, 'create:brass_casing': {'done': True, 'criteria': {'x': '2026-12-29 13:00:00 +0000'}},
        'minecraft:story/root': {'done': True, 'criteria': {}}, 'minecraft:end/kill_dragon': {'done': False, 'criteria': {}}, 'DataVersion': 1}))
    import zipfile
    game = s / 'libraries/net/neoforged/minecraft-server-patched/1/minecraft-server-patched-1.jar'
    game.parent.mkdir(parents=True)
    show = lambda key, **k: json.dumps({'display': {'title': {'translate': key + '.title'}, 'description': {'translate': key + '.description'}, **k}})
    with zipfile.ZipFile(game, 'w') as z:
        z.writestr('assets/minecraft/lang/en_us.json', json.dumps({'a.stone.title': 'Stone Age', 'a.stone.description': 'Mine Stone', 'a.dragon.title': 'Free the End'}))
        z.writestr('data/minecraft/advancement/story/mine_stone.json', show('a.stone'))
        z.writestr('data/minecraft/advancement/story/root.json', show('a.root', announce_to_chat=False))
        z.writestr('data/minecraft/advancement/end/kill_dragon.json', show('a.dragon', frame='goal'))
        z.writestr('data/minecraft/advancement/recipes/x.json', '{"display": {}}')
        z.writestr('data/minecraft/advancement/broken.json', '{oops')
    (s / 'mods').mkdir()
    with zipfile.ZipFile(s / 'mods/create.jar', 'w') as z:
        z.writestr('data/create/advancement/brass_casing.json', show('advancement.create.brass_casing'))
    (s / 'mods/broken.jar').write_bytes(b'not a zip')
    return s


@pytest.fixture
def bot(tmp_path, monkeypatch):
    """A fresh bot with its own folders, a clock the test can move, and no threads."""
    for k in ('logs', 'status', 'state'):
        (tmp_path / k).mkdir()
    monkeypatch.setenv('BOT_LOG', str(tmp_path / 'logs/latest.log'))
    monkeypatch.setenv('BOT_STATUS', str(tmp_path / 'status/status.json'))
    monkeypatch.setenv('BOT_STATE', str(tmp_path / 'state/state.json'))
    monkeypatch.setenv('BOT_POSTS', 'joins,deaths,achievements')
    for name in ('DISCORD_WEBHOOK', 'DISCORD_ALERT_WEBHOOK', 'DISCORD_BOT_TOKEN', 'BOT_TEST_SPEED'):
        monkeypatch.delenv(name, raising=False)
    sys.modules.pop('mcbot.bot', None)
    import importlib
    b = importlib.import_module('mcbot.bot')
    b.clock = [1_800_000_000.0]
    fake = type('time', (), {'time': staticmethod(lambda: b.clock[0]), 'sleep': staticmethod(lambda s: None), 'strftime': staticmethod(lambda f: '00:00:00')})
    monkeypatch.setattr(b, 'time', fake)

    def posts():
        out = []
        while not b.outbox.empty():
            out.append(b.outbox.get()[0])
        return out
    b.posts, b.folder = posts, tmp_path
    return b


def line(text, source='net.minecraft.server.MinecraftServer/'):
    return f'[29Dec2026 12:00:00.000] [Server thread/INFO] [{source}]: {text}\n'
