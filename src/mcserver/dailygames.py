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


def regulars(server):
    """The statistics of everyone who has played for at least 10 minutes."""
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
    return players


def playerdle(server):
    players = regulars(server)
    if len(players) < 2:
        return None
    answer = pick.choice(sorted(players))
    others = sorted((n for n in players if n != answer), key=lambda n: -players[n]['minecraft:custom']['minecraft:play_time'])[:24]
    return {'answer': answer, 'clues': clues(players[answer]), 'players': sorted([answer, *others], key=str.lower)}


# Questions for two players, and for three or more. None use the totals that /player and /top show.
THINGS = {
    'mined': ('Who has mined more **{}**?', 'Who has mined the most **{}**?'), 'crafted': ('Who has crafted more **{}**?', 'Who has crafted the most **{}**?'),
    'picked_up': ('Who has picked up more **{}**?', 'Who has picked up the most **{}**?'), 'dropped': ('Who has thrown away more **{}**?', 'Who has thrown away the most **{}**?'),
    'used': ('Who has used **{}** more often?', 'Who has used **{}** the most?'), 'killed': ('Who has killed **{}** more often?', 'Who has killed **{}** the most?'),
    'killed_by': ('Who has been killed by **{}** more often?', 'Who has been killed by **{}** the most?'), 'broken': ('Who has worn out **{}** more often?', 'Who has worn out **{}** the most?')}
HABITS = {   # statistic: (more, most, divide by, unit)
    'boat_one_cm': ('travelled further by boat', 'travelled the furthest by boat', 100, 'blocks'), 'swim_one_cm': ('swum further', 'swum the furthest', 100, 'blocks'),
    'sprint_one_cm': ('sprinted further', 'sprinted the furthest', 100, 'blocks'), 'fall_one_cm': ('fallen further in total', 'fallen the furthest in total', 100, 'blocks'),
    'climb_one_cm': ('climbed higher in total', 'climbed the highest in total', 100, 'blocks'), 'sneak_time': ('spent longer sneaking', 'spent the longest sneaking', 20, 'seconds'),
    'damage_taken': ('lost more health', 'lost the most health', 20, 'hearts'), 'damage_dealt': ('dealt more damage', 'dealt the most damage', 20, 'hearts'),
    'open_chest': ('opened more chests', 'opened the most chests', 1, ''), 'drop': ('thrown away more items', 'thrown away the most items', 1, ''),
    'talked_to_villager': ('talked to villagers more often', 'talked to villagers the most', 1, ''), 'sleep_in_bed': ('slept in a bed more often', 'slept in a bed the most', 1, ''),
    'interact_with_crafting_table': ('used a crafting table more often', 'used a crafting table the most', 1, ''), 'interact_with_furnace': ('used a furnace more often', 'used a furnace the most', 1, '')}


def who_did_more(server, rounds=5):
    """Five questions, from a big difference between the players to a close one."""
    players = regulars(server)
    if len(players) < 2:
        return None
    topics = []   # (kind, question for two, question for more, unit, {player: value})
    for key, (more, most, scale, unit) in HABITS.items():
        topics.append(('habit', f'Who has {more}?', f'Who has {most}?', unit, {n: round(s['minecraft:custom'].get('minecraft:' + key, 0) / scale) for n, s in players.items()}))
    for kind, (more, most) in THINGS.items():
        for item in sorted({i for s in players.values() for i in s.get('minecraft:' + kind, {})}):
            topics.append((kind, more.format(nice(item)), most.format(nice(item)), '', {n: s.get('minecraft:' + kind, {}).get(item, 0) for n, s in players.items()}))
    choices = []
    for topic in topics:
        for size in {2, min(len(players), 3)}:
            for _ in range(3):
                group = pick.sample(sorted(players), size)
                first, second = sorted((topic[4][n] for n in group), reverse=True)[:2]
                if first > second:   # never a tie, and never something nobody has done
                    choices.append((second / first, first >= 5, topic, group))
    choices = [c for c in choices if c[1]] or choices   # 1 against 0 says little
    out, asked = [], set()
    for n in range(rounds):
        left = [c for c in choices if c[2][1] not in asked]
        if not left:
            return None
        low, high = n / rounds, (n + 1) / rounds
        off = min(max(low - c[0], c[0] - high, 0) for c in left)
        fits = [c for c in left if max(low - c[0], c[0] - high, 0) <= off]
        kind = pick.choice(sorted({c[2][0] for c in fits}))   # so that the longest list of items does not take over
        _, _, topic, group = pick.choice([c for c in fits if c[2][0] == kind])
        asked.add(topic[1])
        out.append({'question': topic[1] if len(group) == 2 else topic[2], 'unit': topic[3], 'values': {name: topic[4][name] for name in group}})
    return out


def read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def puzzles(server, folder, day, number, old, keep):
    """Make one day's games. The ones in keep stay as they are."""
    used = old.get('used', [])
    work_for = {'where': lambda: where_is_this(server, folder, number, used), 'who': lambda: playerdle(server), 'more': lambda: who_did_more(server)}
    new = {k: keep[k] for k in work_for if k in keep}
    for name, work in work_for.items():
        if name in new:
            continue
        try:
            new[name] = work()
        except Exception as e:   # one game failing must not stop the others
            print(f'Could not make {name}: {e!r}')
            new[name] = None
        if name == 'where' and new[name]:
            used = [*used, [new[name]['x'], new[name]['z']]][-60:]
    return {'day': day, 'number': number, 'used': used, **new}


def write(path, data):
    with open(path + '.new', 'w') as f:
        json.dump(data, f)
    os.replace(path + '.new', path)


def make(server, folder, zone, now=None):
    """Runs every minute. Makes today's games if they are missing, and tomorrow's shortly before midnight.

    The bot changes from games.json to next.json by its own clock, so new games start at exactly 0:00:00.
    """
    now = now or datetime.datetime.now(zoneinfo.ZoneInfo(zone))
    path, following = os.path.join(folder, 'games.json'), os.path.join(folder, 'next.json')
    day, tomorrow = (d.strftime('%Y-%m-%d') for d in (now, now.date() + datetime.timedelta(days=1)))
    old, ready = read(path), read(following)
    if old.get('day', '') < day:
        if ready.get('day') == day:
            os.replace(following, path)
            old = ready
        else:
            old = puzzles(server, folder, day, old.get('number', 0) + 1, old, {})
            write(path, old)
    elif not all(game in old for game in ('where', 'who', 'more')):   # a new kind of game joins today's
        old = puzzles(server, folder, old['day'], old['number'], old, old)
        write(path, old)
    if (now.hour, now.minute) >= (23, 50) and old['day'] == day and read(following).get('day') != tomorrow:
        write(following, puzzles(server, folder, tomorrow, old['number'] + 1, old, {}))
    for image in glob.glob(os.path.join(folder, 'where-*.png')):
        if not old['number'] - 1 <= int(os.path.basename(image)[6:-4]) <= old['number'] + 1:
            os.remove(image)
