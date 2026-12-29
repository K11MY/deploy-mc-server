"""Reads Minecraft's own statistics and achievements for the Discord bot."""
import calendar, glob, json, os, time, zipfile


def text_of(part, words):
    """Turn a title from a data file into plain English."""
    if isinstance(part, str):
        return part
    if isinstance(part, list):
        return ''.join(text_of(p, words) for p in part)
    if isinstance(part, dict):
        out = words.get(part.get('translate'), part.get('fallback', '')) if 'translate' in part else part.get('text', '')
        for value in part.get('with', []):
            out = out.replace('%s', text_of(value, words), 1)
        return out + ''.join(text_of(p, words) for p in part.get('extra', []))
    return ''


def catalogue(server, cache):
    """Titles of every achievement the game announces, from the game and the mods. Rebuilt when the mods change."""
    jars = sorted(glob.glob(server + '/libraries/net/neoforged/minecraft-server-patched/*/*.jar') + glob.glob(server + '/mods/*.jar'))
    key = [[os.path.basename(j), os.path.getsize(j)] for j in jars]
    try:
        with open(cache) as f:
            saved = json.load(f)
        if saved['key'] == key:
            return saved['titles']
    except (OSError, ValueError, KeyError):
        pass
    words, found = {}, {}
    for jar in jars:
        try:
            z = zipfile.ZipFile(jar)
        except (OSError, zipfile.BadZipFile):
            continue
        with z:
            for name in z.namelist():
                parts = name.split('/')
                lang = parts[0] == 'assets' and name.endswith('/lang/en_us.json')
                if not lang and not (len(parts) > 3 and parts[0] == 'data' and parts[2] == 'advancement' and parts[3] != 'recipes' and name.endswith('.json')):
                    continue
                try:
                    data = json.loads(z.read(name).decode('utf-8-sig'), strict=False)
                except (OSError, ValueError, zipfile.BadZipFile):
                    continue   # one odd file must not hide the rest
                if lang:
                    words.update({k: v for k, v in data.items() if isinstance(v, str)})
                elif (show := data.get('display')) and show.get('announce_to_chat', True):
                    found[f'{parts[1]}:{"/".join(parts[3:])[:-5]}'] = show
    titles = {k: {'title': text_of(d.get('title'), words) or readable(k), 'about': text_of(d.get('description'), words), 'frame': d.get('frame', 'task')} for k, d in found.items()}
    with open(cache + '.new', 'w') as f:
        json.dump({'key': key, 'titles': titles}, f)
    os.replace(cache + '.new', cache)
    return titles


def readable(key):
    """Some mods ship no English titles: turn create:andesite_casing into Andesite Casing."""
    return key.split(':')[-1].split('/')[-1].replace('_', ' ').title()


def when(text):
    try:
        return calendar.timegm(time.strptime(text, '%Y-%m-%d %H:%M:%S %z')) - time.strptime(text, '%Y-%m-%d %H:%M:%S %z').tm_gmtoff
    except (ValueError, TypeError):
        return 0


def people(server, cache, before):
    """Everyone's numbers. If a file is being written right now, keep what was read last time."""
    titles, out = catalogue(server, cache), {}
    with open(server + '/usercache.json') as f:
        names = {u['uuid']: u['name'] for u in json.load(f)}
    for path in glob.glob(server + '/world/players/stats/*.json'):
        uuid = os.path.basename(path)[:-5]
        name = names.get(uuid)
        if not name:
            continue
        try:
            with open(path) as f:
                stats = json.load(f)['stats']
            earned = {}
            if os.path.exists(path.replace('/stats/', '/advancements/')):
                with open(path.replace('/stats/', '/advancements/')) as f:
                    earned = json.load(f)
        except (OSError, ValueError, KeyError):
            if name in before:
                out[name] = before[name]
            continue
        c = {k.split(':')[1]: v for k, v in stats.get('minecraft:custom', {}).items()}
        won = [dict(titles[k], time=max(map(when, v.get('criteria', {}).values()), default=0)) for k, v in earned.items() if k in titles and isinstance(v, dict) and v.get('done')]
        won.sort(key=lambda a: -a['time'])
        out[name] = {'played': c.get('play_time', 0) / 20, 'deaths': c.get('deaths', 0), 'mobs': c.get('mob_kills', 0), 'jumps': c.get('jump', 0), 'fish': c.get('fish_caught', 0),
                     'walked': sum(v for k, v in c.items() if k.endswith('_one_cm') and k != 'fall_one_cm') / 100,
                     'mined': sum(stats.get('minecraft:mined', {}).values()), 'crafted': sum(stats.get('minecraft:crafted', {}).values()),
                     'achieved': len(won), 'achievements': won[:12]}
    return out
