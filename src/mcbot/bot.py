"""Posts Minecraft server alerts and game events to Discord.

Runs in a container with read-only access to the server's log and to a status file the host writes every minute.
It cannot control the server; the most it can do is ask for a restart. Without a webhook it only prints what it would post.
With a bot token it also answers slash commands; see slash.py.
"""
import collections, datetime, glob, gzip, json, os, queue, random, re, sys, threading, time, urllib.error, urllib.request
import zoneinfo

env = os.environ.get
MAIN = env('DISCORD_WEBHOOK', '').strip()
ALERTS = env('DISCORD_ALERT_WEBHOOK', '').strip()   # optional: a channel only the owner can see
TOKEN = env('DISCORD_BOT_TOKEN', '').strip()
API = env('DISCORD_API', 'https://discord.com/api/v10')   # tests use a pretend Discord
owner = {}
LOG, STATUS, STATE = env('BOT_LOG', '/logs/latest.log'), env('BOT_STATUS', '/status/status.json'), env('BOT_STATE', '/state/state.json')
ZONE = zoneinfo.ZoneInfo(env('BOT_TIMEZONE', 'UTC'))
RECAP = env('BOT_RECAP_TIME', '21:00')
WEEKLY = env('BOT_WEEKLY_DAY', 'Sunday')   # the private weekly report comes at the recap time on this day
DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
POSTS = set(env('BOT_POSTS', 'joins,deaths').replace(' ', '').split(','))   # which game events to post
SPEED = float(env('BOT_TEST_SPEED', '1'))   # tests run the clock faster
TICK, LEAVE_HOLD, MINUTE = 5 / SPEED, 120 / SPEED, 60 / SPEED
RED, YELLOW, GREEN, BLUE = 0xe78284, 0xe5c890, 0xa6d189, 0x8caaee
LIMIT = 1900   # Discord refuses messages over 2000 characters

EVENT = re.compile(r'^\[[^\]]+\] \[Server thread/INFO\] \[[^\]]*MinecraftServer/?\]: (?:System chat: )?(.*)$')
JOINED = re.compile(r'^(\w{2,16}) (joined|left) the game$')
AWARD = re.compile(r'^(\w{2,16}) has (made the advancement|reached the goal|completed the challenge) \[(.+)\]$')
DEATH = re.compile(r'^(\w{2,16}) ((?:was|fell|drowned|died|blew up|burned|went|walked|tried to swim|hit the ground|experienced|suffocated|starved|froze'
                   r'|withered|didn\'t want|discovered|left the confines|got|choked|bled|tripped)\b.*)$')
DONE = re.compile(r'^\[[^\]]+\] \[Server thread/INFO\] \[[^\]]*DedicatedServer/?\]: Done \(', re.M)
START = re.compile(r'^\[[^\]]+\] \[main/')   # only a starting server writes from this thread
outbox = queue.Queue(maxsize=500)


def say(text):
    print(time.strftime('%H:%M:%S'), text, flush=True)


def safe(text):
    """Player-made text, such as item names, must not ping people or add links and formatting."""
    text = re.sub(r'([\\`*_{}\[\]()#+!|<>~:])', r'\\\1', text[:200])
    return text.replace('@', '@\u200b').replace('://', ':\u200b//')


# ---- Posting ----
def post(text, colour=None, private=False, file=None):
    """Queue a message. Messages with a colour are alerts; private ones go only to the bot's owner. file is (name, content)."""
    try:
        outbox.put_nowait((text, colour, private, file))
    except queue.Full:
        say('Too many unsent messages; dropped one')


def post_event(kind, text):
    if kind in POSTS:
        post(text)


def form(body, file):
    """The same message with a file attached, as Discord wants it."""
    edge = 'file-' + os.urandom(16).hex()
    name = re.sub(r'[^\w.-]', '', file[0])
    head = (f'--{edge}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n{json.dumps(body)}\r\n'
            f'--{edge}\r\nContent-Disposition: form-data; name="files[0]"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n')
    return head.encode() + file[1] + f'\r\n--{edge}--\r\n'.encode(), 'multipart/form-data; boundary=' + edge


def call(url, body=None, token=None, file=None):
    """Ask Discord something and return its answer, or None if it refused or cannot be reached."""
    headers = {'Content-Type': 'application/json', 'User-Agent': 'DiscordBot (https://discord.com, 1.0)' if token else 'minecraft-bot/1.0'}
    if token:
        headers['Authorization'] = 'Bot ' + token
    data = json.dumps(body).encode() if body is not None else None
    if file:
        data, headers['Content-Type'] = form(body, file)
    request = urllib.request.Request(url, data, headers)
    for wait in (2, 10, 30, 120, 300, None):
        final = False
        try:
            with urllib.request.urlopen(request, timeout=15) as answer:
                return json.loads(answer.read() or '{}')
        except urllib.error.HTTPError as e:
            problem, final = f'HTTP {e.code}', e.code in (400, 401, 403, 404)
            if e.code == 429 and wait:   # Discord says how long to wait
                try:
                    wait = max(1, min(600, float(e.headers.get('Retry-After', wait))))
                except ValueError:
                    pass
        except (OSError, ValueError) as e:
            problem = type(e).__name__   # never print the URL: it can be a secret
        if final or wait is None:
            say(f'Discord refused the message ({problem}); check the {"bot token, and that you allow private messages" if token else "webhook"}' if final
                else f'Gave up sending a message ({problem})')
            return None
        time.sleep(wait / SPEED)


def send(url, text, colour, token=None, file=None):
    body = {'allowed_mentions': {'parse': []}}   # never ping anyone
    if not token:
        body['username'] = 'Minecraft'
    if colour:
        body['embeds'] = [{'description': text[:LIMIT], 'color': colour}]
    else:
        body['content'] = text[:LIMIT]
    return call(url, body, token, file) is not None


def send_private(text, colour, file=None):
    """Tell only the owner: in the private alert channel if there is one, otherwise in a private message from the bot. Never in the chat."""
    if ALERTS:
        return send(ALERTS, text, colour, file=file)
    if not TOKEN:
        say('Nowhere to send that privately: there is no bot token')
        return False
    if 'channel' not in owner:
        app = call(API + '/oauth2/applications/@me', token=TOKEN)
        user = app and (app['team']['owner_user_id'] if app.get('team') else app['owner']['id'])
        channel = user and call(API + '/users/@me/channels', {'recipient_id': user}, TOKEN)
        if not channel:
            return False
        owner['channel'] = channel['id']
    return send(f'{API}/channels/{owner["channel"]}/messages', text, colour, TOKEN, file)


def sender():
    held = None
    while True:
        text, colour, private, file = held or outbox.get()
        held = None
        if not colour:
            time.sleep(2 / SPEED)   # let game events that happen together share one message
            while not outbox.empty():
                other = outbox.get()
                if other[1] or len(text) + len(other[0]) >= LIMIT:
                    held = other
                    break
                text += '\n' + other[0]
        say(f'{"PRIVATE " if private else ""}{"ALERT " if colour else ""}{text}')
        try:
            if private:
                send_private(text, colour, file)
            elif MAIN:
                send(MAIN, text, colour)
        except Exception as e:   # an unexpected answer must not stop later messages
            say(f'Could not send a message: {type(e).__name__}')


# ---- Memory between restarts ----
def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save():
    try:
        with open(STATE + '.new', 'w') as f:
            json.dump(state, f)
        os.replace(STATE + '.new', STATE)
    except OSError as e:
        say(f'Could not save the state: {e.strerror}')


state = load()
for key, empty in (('players', []), ('online', {}), ('since', {}), ('deaths', {}), ('day', {}), ('week', {}), ('alerts', {}), ('seen', {})):
    state.setdefault(key, empty)


def today():
    d = state['day']
    for key, empty in (('played', {}), ('deaths', []), ('awards', {})):
        d.setdefault(key, empty)
    return d


# ---- Game events ----
leaving = {}   # players who left a moment ago, in case they are only reconnecting


def played(name, until):
    since = state['online'].get(name)
    if since:
        today()['played'][name] = today()['played'].get(name, 0) + max(0, until - since)


def count():
    n = len(state['online'])
    return f'{n} online' if n else 'nobody online'


def event(line):
    found = EVENT.match(line)
    if not found:
        return
    text, now = found[1], time.time()
    if m := JOINED.match(text):
        name = m[1]
        if m[2] == 'joined':
            state['online'].setdefault(name, now)
            state['since'].setdefault(name, now)
            if name not in state['players']:
                state['players'].append(name)
                post_event('joins', f'🎉 **{safe(name)}** joined for the first time. Welcome! ({count()})')
            elif not leaving.pop(name, None):
                post_event('joins', f'👋 **{safe(name)}** joined ({count()})')
        elif name in state['online']:
            played(name, now)
            del state['online'][name]
            state['since'].pop(name, None)
            leaving[name] = now
    elif m := AWARD.match(text):
        icon = {'made': '🏆', 'reached': '🎯', 'completed': '🌟'}[m[2].split()[0]]
        today()['awards'][m[1]] = today()['awards'].get(m[1], 0) + 1
        post_event('achievements', f'{icon} **{safe(m[1])}** {m[2].replace("made the advancement", "earned")} **{safe(title(m[3]))}**')
    elif (m := DEATH.match(text)) and m[1] in state['players']:
        n = state['deaths'][m[1]] = max(state['deaths'].get(m[1], 0), state['seen'].get('deaths', {}).get(m[1], 0)) + 1
        today()['deaths'].append(f'{m[1]} {m[2]}'[:200])
        post_event('deaths', f'💀 **{safe(m[1])}** {safe(m[2])} (death #{n})')


def title(text):
    """Some mods have no English titles, so the log shows advancement.create.andesite_casing."""
    if re.fullmatch(r'advancements?\.[\w./]+', text):
        return text.removesuffix('.title').replace('/', '.').split('.')[-1].replace('_', ' ').title()
    return text


def goodbyes():
    for name, when in list(leaving.items()):
        if time.time() - when >= LEAVE_HOLD:
            del leaving[name]
            post_event('joins', f'🚪 **{safe(name)}** left ({count()})')


def learn(size):
    """First run: find out from the existing logs who has played before and who is online now, without posting."""
    for path in sorted(glob.glob(os.path.join(os.path.dirname(LOG), '*.log.gz'))) + [LOG]:
        state['online'] = {}
        try:
            with (gzip.open if path.endswith('.gz') else open)(path, 'rb') as f:
                text = f.read(size if path == LOG else 50_000_000).decode('utf-8', 'replace')
        except (OSError, EOFError):
            continue
        for line in text.splitlines():
            found = EVENT.match(line)
            if found and (m := JOINED.match(found[1])):
                if m[1] not in state['players']:
                    state['players'].append(m[1])
                if m[2] == 'joined':
                    state['online'][m[1]] = time.time()
                else:
                    state['online'].pop(m[1], None)


def quiet_restart():
    """Did the daily backup cause this restart? It leaves a note for the bot just before it starts the server again."""
    try:
        note = os.path.getmtime(os.path.join(os.path.dirname(STATUS), 'quiet-restart'))
    except OSError:
        return False
    if note == state.get('quiet_note') or abs(time.time() - note) > 10 * MINUTE:
        return False
    state['quiet_note'] = note   # each note is good for one restart
    return True


def restarting(ready):
    """The server has started a new log. If it fails and tries again before it was ready, that is still the same restart."""
    if state.get('restart'):
        return
    quiet = quiet_restart() or any(k in state['alerts'] for k in ('down', 'failed', 'off'))   # those say themselves when it is over
    state['restart'] = {'at': time.time(), 'quiet': quiet}
    if not quiet and not ready:
        post('🔄 **The server is restarting.** It should be back in a minute or two.', YELLOW)


def restarted():
    r = state.pop('restart', None)
    if r and not r['quiet'] and 'slow' not in state['alerts']:
        post('✅ **The server is back.** You can join again.', GREEN)


def read_log():
    """Read new complete lines. Minecraft starts a new latest.log every time it starts, and also with the first line of a new day."""
    try:
        with open(LOG, 'rb') as f:
            first, size = f.readline(300).decode('utf-8', 'replace'), os.fstat(f.fileno()).st_size
            if not first.endswith('\n') and len(first) < 300:
                return   # nothing complete yet
            if 'log' not in state:
                learn(size)
                state.update(log=first, offset=size)
            new = first != state['log'] or size < state['offset']
            started = new and START.match(first)
            if started:
                for name in list(state['online']):
                    played(name, time.time())
                    del state['online'][name]
                state['since'] = {}
            if new:
                state.update(log=first, offset=0)
            f.seek(state['offset'])
            data = f.read(4_000_000)
    except FileNotFoundError:
        return
    end = data.rfind(b'\n') + 1
    state['offset'] += end
    text = data[:end].decode('utf-8', 'replace')
    if started:
        restarting(ready=DONE.search(text))
    for line in text.splitlines():
        if DONE.match(line):
            restarted()
        event(line)


# ---- Alerts ----
pending = {}


# The chat only hears whether people can play. Everything else goes privately to the owner.
PUBLIC = {'down', 'failed', 'off', 'slow'}


def check(key, bad, after, problem, fixed, colour=RED):
    """Post once when something has been bad for a while, and once when it is fine again."""
    now = time.time()
    if not bad:
        pending.pop(key, None)
        if state['alerts'].pop(key, None):
            post(f'✅ {fixed}', GREEN, key not in PUBLIC)
    elif key not in state['alerts'] and now - pending.setdefault(key, now) >= after * MINUTE:
        state['alerts'][key] = now
        post(problem, colour, key not in PUBLIC)


def rises(key, value):
    """How much a counter went up since the last look."""
    old = state['seen'].get(key)
    state['seen'][key] = value
    return max(0, value - old) if old is not None else 0


lag_times = collections.deque(maxlen=200)
latest = {}


def read_status():
    try:
        with open(STATUS) as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {'time': 0}
    check('monitor', time.time() - s['time'] > 5 * MINUTE, 0, '⚠️ **Monitoring has stopped.** I no longer get status updates from the server machine.',
          'Monitoring is working again.', YELLOW)
    if time.time() - s['time'] > 5 * MINUTE:
        return
    state['seen']['deaths'] = {n: p['deaths'] for n, p in s.get('people', {}).items()}   # the game's own count, from before this bot existed
    latest.clear()
    latest.update(s)
    if 'since' not in state['week']:
        new_week(s)
    week = state['week']
    if s['players'] > week['peak'][0]:
        week['peak'] = [s['players'], time.time()]
    up = s['state'] == 'active'
    still = lambda key: key in state['alerts'] and not s['answers']   # it is only over when people can join again
    check('down', still('down') or (up and not s['answers'] and s['uptime'] > 300), 2, '🚨 **The server is not answering.** It should restart by itself within a few minutes.',
          'The server is answering again.')
    check('failed', still('failed') or s['state'] == 'failed', 0, '🚨 **The server has crashed** and did not restart.', 'The server is running again.')
    check('off', still('off') or s['state'] == 'inactive', 2, '💤 **The server is down.** It has been switched off.', 'The server is back on.', YELLOW)
    r = state.get('restart')
    if r and s['answers'] and s['time'] - r['at'] > 2 * MINUTE:   # it is up, even if the log did not say so
        restarted()
        r = None
    check('slow', bool(r) and time.time() - r['at'] > 5 * MINUTE and not any(k in state['alerts'] for k in ('down', 'failed', 'off')), 0,
          '🚨 **The server is down.** It has not come back after a restart.', '**The server is back.** You can join again.')
    frozen, crashed, lag = rises('watchdog', s['watchdog_restarts']), rises('crashes', s['crash_restarts']), rises('lag', s['lag'])
    for key, n in (('frozen', frozen), ('crashed', crashed), ('lag', lag)):
        week[key] += n
    if frozen:
        post('🔄 **The server was restarted automatically** because it had stopped answering.', YELLOW)
    if crashed:
        post('💥 **The server crashed and was restarted automatically.**', RED)
    if s['crash_report'] and s['crash_report'] != state['seen'].get('report', s['crash_report']):
        post(f'📄 New crash report: `{re.sub(r"[^\w.-]", "", s["crash_report"])}`', RED, private=True)
    state['seen']['report'] = s['crash_report']
    lag_times.extend([time.time()] * min(50, lag))
    recent = sum(time.time() - t < 10 * MINUTE for t in lag_times)
    check('lag', recent >= 5, 0, f'🐌 **The server is lagging:** {recent} warnings in 10 minutes.', 'The lag has cleared.', YELLOW)
    b = s['backup']
    check('backup', not b or b['age'] > 26 * 3600 or b['result'] != 'success', 10,
          '💾 **The last backup failed or is too old.** Run `just backups` to check.', 'Backups are working again.')
    check('watchdog', not s['watchdog_on'], 15, '⚠️ **The automatic restart check is off.**', 'The automatic restart check is on again.', YELLOW)
    check('memory', s.get('free_memory_gb', 99) < 0.75, 5, f'🧠 **The machine is almost out of memory:** {s.get("free_memory_gb", 0):.1f} GB free. Restarting the server when nobody is playing frees it.',
          'There is enough memory again.')
    if up and s['answers']:   # says nothing while the server is off or starting
        check('voice', s.get('voice') is False, 3, '🔇 **Voice chat has stopped,** but the game still works. Restarting the server should bring it back.', 'Voice chat is working again.', YELLOW)
    check('reboot', bool(s.get('reboot_needed')), 0, '🔁 **Security updates are waiting for a reboot of the machine.** When nobody is playing, run `sudo reboot`. Everything starts again by itself.',
          'The machine has rebooted and the updates are active.', YELLOW)
    for d in s['disks']:
        check('disk ' + d['name'], d['percent'] >= 90 or d['free_gb'] < 1, 5, f'💽 **{d["name"]} is almost full:** {d["percent"]:.0f}% used, {d["free_gb"]:.1f} GB free.',
              f'{d["name"]} has enough space again.', YELLOW)


# ---- Daily recap ----
def length(seconds):
    h, m = int(seconds // 3600), int(seconds % 3600 // 60)
    return f'{h}h {m}m' if h else f'{m}m'


def games_today():
    """One recap line about the daily games, if anyone played."""
    try:
        from . import games
        number = games.current(os.path.dirname(STATUS))['number']
        with open(os.path.join(os.path.dirname(STATE), 'games.json')) as f:
            played_games = json.load(f)
    except (OSError, ValueError, KeyError):
        return None
    scores = []
    for user, plays in played_games['days'].get(str(number), {}).items():
        done = [p['points'] for p in plays.values() if p['points'] is not None]
        if done:
            scores.append((sum(done), played_games['people'][user]['name']))
    if not scores:
        return None
    return '🎮 Daily games: ' + ', '.join(f'**{safe(name)}** {n}' for n, name in sorted(scores, reverse=True)[:10]) + '. Still time for `/whereisthis`, `/playerdle` and `/whodidmore`!'


def recap(force=False):
    now = datetime.datetime.now(ZONE)
    if not force:
        due = now.strftime('%H:%M') >= RECAP
        date = now.strftime('%Y-%m-%d')
        if 'recap' not in state:
            state['recap'] = date if due else ''
        if not due or state['recap'] == date:
            return
        state['recap'] = date
    for name in state['online']:
        played(name, time.time())
        state['online'][name] = time.time()
    d = today()
    state['day'] = {}
    games = games_today()
    if not d['played'] and not d['deaths'] and not games:
        return
    lines = ['🌄 **Today on the server**']
    for name, seconds in sorted(d['played'].items(), key=lambda x: -x[1])[:10]:
        dead, won = sum(t.split()[0] == name for t in d['deaths']), d['awards'].get(name, 0)
        extra = [f'{dead} death{"s" * (dead != 1)}'] * bool(dead) + [f'{won} advancement{"s" * (won != 1)}'] * bool(won)
        lines.append(f'- **{safe(name)}** played {length(seconds)}' + (': ' + ', '.join(extra) if extra else ''))
    if d['deaths']:
        who, how = random.choice(d['deaths']).split(' ', 1)
        lines.append(f'🪦 Death of the day: **{safe(who)}** {safe(how)}')
    if games:
        lines.append(games)
    post('\n'.join(lines))


def beside(name):
    """A file that the server machine writes next to the status, or an empty one."""
    try:
        with open(os.path.join(os.path.dirname(STATUS), name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def read_update():
    """Tell the owner how an update from /update ended, even if the bot was restarted meanwhile."""
    r = beside('update-result.json')
    if not r or r['state'] == 'running' or r['time'] <= state['seen'].get('update', 0):
        return
    state['seen']['update'] = r['time']
    title, colour = {'ok': ('✅ **Updated, and the server is running**', GREEN), 'partly': ('⚠️ **Updated, but not everything went well**', YELLOW),
                     'refused': ('⚠️ **Nothing was updated**', YELLOW)}.get(r['state'], ('❌ **The update failed**', RED))
    file = None
    if r.get('pack'):
        try:
            with open(os.path.join(os.path.dirname(STATUS), 'player-pack.zip'), 'rb') as f:
                file = (r['pack'], f.read(8_000_000))
        except OSError:
            pass
    post(f'{title}\n{r["text"]}', colour, private=True, file=file)


def change(c):
    name = f'[{safe(c["name"])}]({c["link"]})' if c.get('link') else safe(c['name'])
    return f'- {name}: {safe(c["old"])} → {safe(c["new"])}' + ('' if c['side'] == 'server' else ' (players need it too)')


def read_test():
    """Tell the owner when GitHub has finished testing the updates chosen with /update."""
    t = beside('update-test.json')
    if not t or t['state'] == 'testing' or t['time'] <= state['seen'].get('test', 0):
        return
    state['seen']['test'] = t['time']
    lines = [change(c) for c in t['mods'][:15]] + ([f'- ...and {len(t["mods"]) - 15} more'] if len(t['mods']) > 15 else [])
    if t['skipped']:
        lines += ['Left out:', *(f'- {safe(x)}' for x in t['skipped'][:5])]
    if t['state'] == 'passed':
        post('\n'.join(['✅ **These updates passed the test on GitHub**', *lines, '', 'A real server started with them. Use /update to install them when it suits you.']), GREEN, private=True)
    else:
        why = f'[See what went wrong]({t["link"]})' if t['link'] else 'GitHub gave no answer in time.'
        post('\n'.join(['❌ **These updates did not pass the test,** so your server was not changed', *lines, '', why + ' You can try fewer mods with /update.']), RED, private=True)


def news():
    """Tell the owner about each new mod version once. NeoForge has a new beta almost every day, so that alone is no reason for a message."""
    u = beside('updates.json')
    if not u:
        return
    told, now = state['seen'].get('news', {}), {c['name']: c['new'] for c in u['mods']}
    fresh = [c for c in u['mods'] if told.get(c['name']) != c['new']]
    state['seen']['news'] = now if not u['unchecked'] else told | now
    if fresh:
        lines = [f'🔧 **{len(fresh)} new mod update{"s" * (len(fresh) != 1)}**', *map(change, fresh[:8])]
        if len(fresh) > 8:
            lines.append(f'- ...and {len(fresh) - 8} more')
        if any(c['side'] != 'server' for c in fresh):
            lines.append('\n⚠️ Ask players not to update these themselves yet: their version must match the server.')
        post('\n'.join([*lines, '\nRead what changed through the links, then use /update to test and install them.']), BLUE, private=True)


# ---- Weekly report, only for the owner ----
def new_week(s):
    state['week'] = {'since': time.time(), 'frozen': 0, 'crashed': 0, 'lag': 0, 'peak': [0, 0], 'world_gb': s.get('world_gb'),
                     'people': {n: [p['played'], p['deaths']] for n, p in s.get('people', {}).items()}}


def updates():
    """Lines about newer mods, from the file the server machine writes every day."""
    try:
        with open(os.path.join(os.path.dirname(STATUS), 'updates.json')) as f:
            u = json.load(f)
    except (OSError, ValueError):
        u = {'time': 0}
    if time.time() - u['time'] > 3 * 86400:
        return ['🔧 I could not check for mod updates this week. Try `just check`.']
    new = [f'- {safe(m["name"])}: {safe(m["old"])} → {safe(m["new"])}' + ('' if m['side'] == 'server' else ' (players need it too)') for m in u['mods']]
    if u['neoforge']:
        new.append(f'- NeoForge: {safe(u["neoforge"]["old"])} → {safe(u["neoforge"]["new"])} (players need it too)')
    lines = [f'🔧 **{len(new)} update{"s" * (len(new) != 1)} available**', *new[:10]] if new else ['🔧 All mods and NeoForge are up to date.']
    if len(new) > 10:
        lines.append(f'- ...and {len(new) - 10} more')
    if new:
        lines.append('Use /update to test and install them.')
    if u['unchecked']:
        lines.append(f'{u["unchecked"]} could not be checked.')
    return lines


def report(s):
    w, zone = state['week'], lambda t: datetime.datetime.fromtimestamp(t, ZONE)
    lines = [f'📋 **Your weekly report** (since {zone(w["since"]):%A %-d %B})']
    trouble = [f'{what}: {n}' for n, what in ((w['crashed'], 'crash restarts'), (w['frozen'], 'restarts after freezing'), (w['lag'], 'lag warnings')) if n]
    lines.append('⚠️ ' + ', '.join(trouble) if trouble else '✅ No crashes, freezes or lag warnings')
    people = []
    for name, p in s.get('people', {}).items():
        played, deaths = w['people'].get(name, [0, 0])
        if p['played'] - played >= 60:
            people.append((p['played'] - played, p['deaths'] - deaths, name))
    people.sort(reverse=True)
    if people:
        lines.append(f'👥 **{len(people)} played:** ' + ', '.join(f'{safe(n)} {length(t)} ({d} death{"s" * (d != 1)})' for t, d, n in people[:10]))
    else:
        lines.append('👥 Nobody played')
    if w['peak'][0]:
        lines.append(f'📈 Busiest: {w["peak"][0]} online on {zone(w["peak"][1]):%A at %H:%M}')
    if s.get('world_gb') is not None:
        grown = s['world_gb'] - w['world_gb'] if w['world_gb'] is not None else 0
        lines.append(f'🗺️ The world is {s["world_gb"]:.2f} GB' + (f', {grown * 1024:.0f} MB bigger' if grown * 1024 >= 1 else ''))
    lines.append('💽 Free space: ' + ', '.join(f'{d["free_gb"]:.0f} GB on {d["name"][0].lower() + d["name"][1:]}' for d in s['disks']))
    b = s['backup']
    lines.append(f'💾 Last backup: {length(b["age"])} ago, ' + ('worked' if b['result'] == 'success' else '**failed**') if b else '💾 **There are no backups**')
    if s.get('reboot_needed'):
        lines.append('🔁 Security updates are waiting for a reboot')
    return '\n'.join(lines + updates())


def weekly():
    now = datetime.datetime.fromtimestamp(time.time(), ZONE)
    hour, minute = map(int, RECAP.split(':'))
    due = (now - datetime.timedelta(days=(now.weekday() - DAYS.index(WEEKLY)) % 7)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due > now:
        due -= datetime.timedelta(days=7)
    # If the machine was off at that moment, the report comes when it is back
    if latest and state['week'].get('since', now.timestamp()) < due.timestamp() and time.time() - latest['time'] < 5 * MINUTE:
        post(report(latest), BLUE, private=True)
        new_week(latest)


def main():
    if '--test' in sys.argv:
        ok = True
        if '--private' not in sys.argv:
            ok = bool(MAIN) and send(MAIN, '⛏️ Hello! The Minecraft bot can post game events here.', None)
        if ALERTS or TOKEN:
            ok = send_private('🔒 Only you can see this. Warnings about disk space, backups and lag will come here.', GREEN) and ok
        sys.exit(0 if ok else 'The test failed')
    say('Started' + ('' if MAIN else ' without a webhook: messages are only printed here'))
    threading.Thread(target=sender, daemon=True).start()
    if TOKEN:
        from . import slash
        threading.Thread(target=slash.run, args=(TOKEN, state, STATUS, STATE, safe, length, say), daemon=True).start()
    while True:
        for work in (read_log, goodbyes, read_status, read_update, read_test, news, recap, weekly):
            try:
                work()
            except Exception as e:   # one bad reading must not stop the bot
                say(f'{work.__name__}: {e!r}')
        save()
        time.sleep(TICK)


if __name__ == '__main__':
    main()
