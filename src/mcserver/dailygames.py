"""Makes each day's puzzles for the Discord bot from the real world and player statistics."""
import datetime, glob, gzip, json, math, os, random, zoneinfo
from . import worldmap

ACROSS = 8                 # map size in chunks
pick = random.SystemRandom()


def nice(key):
    return key.split(':')[-1].replace('_', ' ').title()


def where_is_this(server, folder, number, used):
    """Choose a varied, explored place and draw it."""
    with gzip.open(server + '/world/level.dat') as f:
        spawn = worldmap.nbt(f.read())['Data']['spawn']['pos']
    world = worldmap.World(server + '/world')
    if len(world.where) < 500:
        return None
    corners, best, looked = list(world.where), None, 0
    pick.shuffle(corners)
    for cx, cz in corners:
        if looked >= 60:   # keep this quick: it runs beside the game
            break
        area = [(cx + i, cz + j) for j in range(ACROSS) for i in range(ACROSS)]
        x, z = cx * 16 + ACROSS * 8, cz * 16 + ACROSS * 8
        if any(a not in world.where for a in area) or any(math.dist((x, z), u) < 130 for u in used[-8:]):
            continue
        looked += 1
        chunks = [world.chunk(*a) for a in area]
        if None in chunks:
            continue
        rows, kinds = worldmap.draw(chunks, ACROSS)
        share = max(kinds.values()) / sum(kinds.values())
        if best is None or share < best[0]:
            best = (share, x, z, rows)
        if share <= 0.65 and sum(n > 100 for n in kinds.values()) >= 4:
            break
    if not best or best[0] > 0.9:
        return None
    _, x, z, rows = best
    image = f'where-{number}.png'
    with open(os.path.join(folder, image), 'wb') as f:
        f.write(worldmap.png(rows, 4))
    xs, zs = [a * 16 for a, _ in world.where], [b * 16 for _, b in world.where]
    return {'x': x, 'z': z, 'image': image, 'spawn': [spawn[0], spawn[2]], 'range': [min(xs), max(xs) + 16, min(zs), max(zs) + 16]}


def clues(stats):
    """Five clues, from vague to easy. None mention the name, or can be looked up with /player or /top."""
    c = {k.split(':')[-1]: v for k, v in stats.get('minecraft:custom', {}).items()}

    def best(kind):
        things = stats.get('minecraft:' + kind)
        return nice(max(things, key=things.get)) if things else None

    def top3(kind, text):
        things = stats.get('minecraft:' + kind, {})
        names = [nice(t) for t in sorted(things, key=things.get, reverse=True)[:3]]
        return text.format(', '.join(f'**{n}**' for n in names)) if len(names) == 3 else None

    def number(key, text, scale=1.0):
        value = c.get(key, 0) / scale
        return text.format(f'{value:,.0f}') if value >= 1 else None
    groups = [
        [number('damage_taken', 'Has lost **{} hearts** of health in total.', 20), number('drop', 'Has thrown **{} items** on the ground.'), number('open_chest', 'Has opened **{} chests**.'),
         number('sneak_time', 'Has spent **{} seconds** sneaking.', 20), number('interact_with_crafting_table', 'Has used a crafting table **{} times**.')],
        [number('boat_one_cm', 'Has travelled **{} blocks** by boat.', 100), number('fall_one_cm', 'Has fallen **{} blocks** in total.', 100), number('swim_one_cm', 'Has swum **{} blocks**.', 100),
         number('sprint_one_cm', 'Has sprinted **{} blocks**.', 100), number('talked_to_villager', 'Has talked to villagers **{} times**.'), number('sleep_in_bed', 'Has slept in a bed **{} times**.')],
        [(b := best('picked_up')) and f'Has picked up more **{b}** than anything else.', (b := best('crafted')) and f'Has crafted more **{b}** than anything else.',
         (b := best('dropped')) and f'Throws away **{b}** more than anything else.'],
        [(b := best('used')) and f'Most used item: **{b}**.', (b := best('mined')) and f'Favourite thing to mine: **{b}**.', (b := best('killed_by')) and f'Worst enemy: **{b}**.',
         (b := best('killed')) and f'Favourite victim: **{b}**.'],
        [top3('mined', 'The three things they mine most: {}.'), top3('picked_up', 'The three things they pick up most: {}.'), top3('used', 'Their three most used items: {}.')],
    ]
    groups = [[t.replace('**1 hearts**', '**1 heart**').replace('**1 times**', '**once**').replace('**1 items**', '**1 item**').replace('**1 chests**', '**1 chest**').replace('**1 blocks**', '**1 block**')
               .replace('**1 seconds**', '**1 second**') for t in g if t] for g in groups]
    out, spare = [], []
    for g in groups:
        pick.shuffle(g)
        out.append(g[0] if g else None)
        spare += g[1:]
    return [t or (spare.pop() if spare else 'Has not done much of anything yet.') for t in out]


def playerdle(server):
    with open(server + '/usercache.json') as f:
        names, players = {u['uuid']: u['name'] for u in json.load(f)}, {}
    for path in glob.glob(server + '/world/players/stats/*.json'):
        name = names.get(os.path.basename(path)[:-5])
        try:
            with open(path) as f:
                stats = json.load(f)['stats']
        except (OSError, ValueError, KeyError):
            continue
        if name and stats.get('minecraft:custom', {}).get('minecraft:play_time', 0) >= 10 * 60 * 20:
            players[name] = stats
    if len(players) < 2:
        return None
    answer = pick.choice(sorted(players))
    others = sorted((n for n in players if n != answer), key=lambda n: -players[n]['minecraft:custom']['minecraft:play_time'])[:24]
    return {'answer': answer, 'clues': clues(players[answer]), 'players': sorted([answer, *others], key=str.lower)}


def make(server, folder, zone):
    """Make today's puzzles, unless that has been done."""
    path, day = os.path.join(folder, 'games.json'), datetime.datetime.now(zoneinfo.ZoneInfo(zone)).strftime('%Y-%m-%d')
    try:
        with open(path) as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {}
    if old.get('day', '') >= day:
        return
    number, used, new = old.get('number', 0) + 1, old.get('used', []), {}
    for name, work in (('where', lambda: where_is_this(server, folder, number, used)), ('who', lambda: playerdle(server))):
        try:
            new[name] = work()
        except Exception as e:   # one game failing must not stop the other
            print(f'Could not make {name}: {e!r}')
            new[name] = None
    if new['where']:
        used = (used + [[new['where']['x'], new['where']['z']]])[-60:]
    with open(path + '.new', 'w') as f:
        json.dump({'day': day, 'number': number, 'used': used, **new}, f)
    os.replace(path + '.new', path)
    for image in glob.glob(os.path.join(folder, 'where-*.png')):
        if os.path.basename(image) not in (f'where-{number}.png', f'where-{number - 1}.png'):
            os.remove(image)
