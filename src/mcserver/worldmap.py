"""Draws small maps from Minecraft's world files, for the "Where Is This?" game. Only ever reads them."""
import collections, glob, gzip, os, re, struct, zlib

NUMBERS = {1: ('b', 1), 2: ('h', 2), 3: ('i', 4), 4: ('q', 8), 5: ('f', 4), 6: ('d', 8)}
# The first match wins, so special cases come before general ones.
COLOURS = [(re.compile(pattern), tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))) for pattern, c in (
    ('water|kelp|seagrass|bubble', '3f76c4'), ('lava|magma', 'd8601c'), ('ice', 'a5c5f5'), ('snow', 'f4f8fa'),
    ('cherry_leaves|pink_|sakura', 'e8a9c9'), ('(orange|origin|maple).*leaves|orange_|pumpkin|jack_o|marigold', 'd98a34'), ('(yellow|golden|aspen).*leaves|sunflower|dandelion|yellow_', 'd9bf3c'),
    ('(red|crimson).*leaves|poppy|red_(tulip|mush|wool|conc)', 'b83a32'), ('white_|lily_of|daisy|azure_bluet|oxeye', 'dedede'), ('(purple|jacaranda|mystic|violet|lavender)', '9a6fc4'),
    ('(blue|cornflower)', '4c62c0'), ('dead.*(leaves|grass|bush)', '94774a'), ('birch_leaves', '7f9f52'), ('(spruce|fir|pine|redwood).*leaves', '3c5f3e'),
    ('(jungle|mangrove|palm).*leaves', '3f9a2c'), ('leaves|azalea|vine', '3f7a2a'), ('red_sand', 'be6621'), ('sandstone|sand|birch_planks|end_stone', 'dccf9e'),
    ('path|farmland', '946f3f'), ('podzol|mycelium', '6b4a2b'), ('moss|cactus|bamboo|sugar_cane|lily_pad', '5f8f32'), ('grass|fern|clover|sprout|bush|crop|wheat|flower|tulip|petal|cattail|reed|barley', '74a845'),
    ('mud|clay|gravel', '88807c'), ('dirt|root|soil', '866043'), ('terracotta', '9a5c42'), ('log|wood|planks|door|sign|stem|fence|stairs|slab|chest|barrel|crafting', '8a6a3e'),
    ('deepslate|basalt|blackstone|coal', '4a4a4e'), ('ore|stone|andesite|diorite|granite|tuff|cobble|brick|calcite', '8b8b8b'), ('mushroom|toadstool|litter|campfire', 'a5826a'))]
WATER, OTHER = COLOURS[0][1], (0x7a, 0x8f, 0x5a)
_seen = {}


def colour(name):
    if name not in _seen:
        short = name.split(':')[-1]
        _seen[name] = next((c for pattern, c in COLOURS if pattern.search(short)), OTHER)
    return _seen[name]


def nbt(data):
    """Decode Minecraft's data format."""
    at = 0

    def number(kind, size):
        nonlocal at
        value = struct.unpack_from('>' + kind, data, at)[0]
        at += size
        return value

    def text():
        nonlocal at
        size = number('H', 2)
        at += size
        return data[at - size:at].decode('utf-8', 'replace')

    def value(kind):
        nonlocal at
        if kind in NUMBERS:
            return number(*NUMBERS[kind])
        if kind == 8:
            return text()
        if kind == 9:
            inner, size = number('b', 1), number('i', 4)
            return [value(inner) for _ in range(size)]
        if kind == 10:
            out = {}
            while inner := number('b', 1):
                name = text()
                out[name] = value(inner)
            return out
        code, width = {7: ('b', 1), 11: ('i', 4), 12: ('q', 8)}[kind]
        size = number('i', 4)
        at += size * width
        return struct.unpack_from(f'>{size}{code}', data, at - size * width)
    kind = number('b', 1)
    text()
    return value(kind)


class World:
    def __init__(self, world):
        self.folder, self.where = os.path.join(world, 'dimensions/minecraft/overworld/region'), {}
        for path in glob.glob(self.folder + '/r.*.mca'):
            rx, rz = map(int, os.path.basename(path).split('.')[1:3])
            with open(path, 'rb') as f:
                table = f.read(4096)
            for i in range(len(table) // 4):
                if start := int.from_bytes(table[i * 4:i * 4 + 3], 'big'):
                    self.where[rx * 32 + i % 32, rz * 32 + i // 32] = (path, start * 4096)

    def chunk(self, x, z):
        """One chunk, or None if it is unfinished or being saved right now."""
        try:
            path, start = self.where[x, z]
            with open(path, 'rb') as f:
                f.seek(start)
                size, packing = struct.unpack('>IB', f.read(5))
                raw = f.read(size - 1)
            c = nbt(zlib.decompress(raw) if packing == 2 else gzip.decompress(raw) if packing == 1 else raw)
        except (KeyError, OSError, ValueError, struct.error, zlib.error, IndexError):
            return None
        return c if (c.get('Status') or c.get('status')) == 'minecraft:full' and (c['xPos'], c['zPos']) == (x, z) else None


def surface(c):
    """The top block and its height for each of the 16x16 columns, row by row from the north."""
    low, packed = c['yPos'] * 16, c['Heightmaps']['WORLD_SURFACE']
    parts = {s['Y']: s['block_states'] for s in c['sections'] if 'block_states' in s}
    out = []
    for i in range(256):
        y = low + (packed[i // 7] >> (i % 7 * 9) & 511) - 1
        states = parts.get(y >> 4)
        name = 'minecraft:air'
        if states:
            palette, entry = states['palette'], 0
            if len(palette) > 1:
                bits = max(4, (len(palette) - 1).bit_length())
                n = (y & 15) * 256 + i
                entry = states['data'][n // (64 // bits)] >> (n % (64 // bits) * bits) & (1 << bits) - 1
            block = palette[entry]
            if isinstance(block, dict):   # a block without properties can be stored as {'': name}
                block = block.get('Name') or block.get('name') or block.get('id') or block.get('', '')
            name = block
        out.append((name, y))
    return out


def draw(chunks, across):
    """Pixels for a square of chunks (rows from the north), shaded by slope like an in-game map."""
    size, blocks = across * 16, {}
    for n, c in enumerate(chunks):
        for i, top in enumerate(surface(c)):
            blocks[n % across * 16 + i % 16, n // across * 16 + i // 16] = top
    rows, kinds = [], collections.Counter()
    for z in range(size):
        row = []
        for x in range(size):
            name, y = blocks[x, z]
            base, north = colour(name), blocks.get((x, z - 1), (0, y))[1]
            kinds[base] += 1
            light = 0.93 if base == WATER else 1.0 if y > north else 0.86 if y == north else 0.7
            row.append(tuple(int(v * light) for v in base))
        rows.append(row)
    return rows, kinds


def png(rows, scale):
    lines = b''.join((b'\0' + b''.join(bytes(p) * scale for p in row)) * scale for row in rows)

    def part(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    head = struct.pack('>IIBBBBB', len(rows[0]) * scale, len(rows) * scale, 8, 2, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + part(b'IHDR', head) + part(b'IDAT', zlib.compress(lines, 9)) + part(b'IEND', b'')
