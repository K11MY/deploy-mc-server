"""Slash commands and daily games, played through with pretend Discord interactions."""
import asyncio, json, time
import pytest
from discord import app_commands
from mcbot import games, slash

PUZZLE = {'day': '2026-12-30', 'number': 5, 'where': {'x': 100, 'z': -200, 'image': 'where-5.png', 'spawn': [0, 0], 'range': [-500, 500, -500, 500]},
          'who': {'answer': 'Alex', 'clues': ['c1', 'c2', 'c3', 'c4', 'c5'], 'players': ['Alex', 'Bo_b']},
          'more': [{'question': f'Q{n}?', 'unit': 'blocks' if n else '', 'values': {'Bo_b': 1000 + n, 'Alex': 5}} for n in range(5)]}
PERSON = {'played': 5025, 'deaths': 3, 'mobs': 1, 'jumps': 2, 'fish': 0, 'walked': 1500, 'mined': 4, 'crafted': 5, 'achieved': 1,
          'achievements': [{'title': 'Stone Age', 'about': 'Mine', 'frame': 'task', 'time': 1}]}
STATUS = {'state': 'active', 'answers': True, 'uptime': 4000, 'players': 1, 'max_players': 20, 'lag': 0, 'backup': {'age': 60, 'result': 'success'}, 'version': 'v',
          'people': {'Alex': PERSON, 'Bo_b': PERSON | {'deaths': 9, 'achieved': 0, 'achievements': []}}}


class User:
    def __init__(self, id, name):
        self.id, self.display_name = id, name


class Interaction:
    def __init__(self, user):
        self.user, self.sent, self.public = user, None, []
        self.response = self.followup = self

    async def send_message(self, content=None, **k):
        self.sent = k | {'content': content}

    async def edit_message(self, **k):
        self.sent = k

    async def defer(self):
        pass

    async def send_modal(self, modal):
        self.sent = {'modal': modal}

    async def send(self, text, **k):
        self.public.append(text)


@pytest.fixture(autouse=True)
def on_puzzle_day(monkeypatch):
    monkeypatch.setattr(games, 'date', lambda: PUZZLE['day'])


class Client:
    """Runs commands and presses buttons as a person would."""
    def __init__(self, folder, bot):
        self.folder, self.bot, self.logged = folder, bot, []
        self.state = {'online': {'Alex': time.time() - 60}, 'since': {'Alex': time.time() - 7500}}
        (folder / 'status/where-5.png').write_bytes(b'png')
        self.puzzle(PUZZLE)
        self.status()
        self.restart()

    def restart(self):
        self.app, self.tree = slash.build(self.state, str(self.folder / 'status/status.json'), str(self.folder / 'state/state.json'), self.bot.safe, self.bot.length, self.logged.append)
        self.app.owners = {1}

    def puzzle(self, p):
        (self.folder / 'status/games.json').write_text(json.dumps(p))

    def status(self, **k):
        (self.folder / 'status/status.json').write_text(json.dumps(STATUS | {'time': time.time()} | k))

    def run(self, name, user=None, **k):
        i = Interaction(user or User(1, 'Al'))
        asyncio.run(self._callback(self.tree.get_command(name).callback, i, k))
        return i.sent

    async def _callback(self, f, i, k):
        await f(i, **k)

    def press(self, shown, label, user=None, pick=None):
        button = next(c for c in shown['view'].children if (getattr(c, 'label', None) or 'menu').startswith(label))
        if pick:
            button._values = [pick]
        i = Interaction(user or User(1, 'Al'))
        asyncio.run(self._callback(button.callback, i, {}))
        return i.public[0] if i.public else i.sent

    def guess(self, shown, x, z, user=None):
        async def go():
            i = Interaction(user or User(1, 'Al'))
            await next(c for c in shown['view'].children if c.label == 'Guess').callback(i)
            modal = i.sent['modal']
            modal.x._value, modal.z._value = str(x), str(z)
            i = Interaction(user or User(1, 'Al'))
            await modal.on_submit(i)
            return i.sent
        return asyncio.run(go())

    def scores(self):
        return json.loads((self.folder / 'state/games.json').read_text())


@pytest.fixture
def client(bot):
    return Client(bot.folder, bot)


def text(shown):
    return shown['embed'].description or ''


def test_every_command_is_valid_for_discord(client):
    names = {c.name for c in client.tree.get_commands()}
    assert names == {'status', 'who', 'playtime', 'deaths', 'top', 'achievements', 'player', 'whereisthis', 'playerdle', 'games', 'restart', 'whodidmore', 'update'}
    for c in client.tree.get_commands():
        assert 0 < len(c.to_dict(client.tree)['description']) <= 100


def test_commands_are_added_to_each_server_once(client, monkeypatch):
    from types import SimpleNamespace
    app, tree = slash.build(client.state, '', '', client.bot.safe, client.bot.length, client.logged.append)
    synced, cleared = [], []

    async def sync(guild=None):
        synced.append((guild.id, len(tree.get_commands(guild=guild))))

    async def clear(app_id, payload):
        cleared.append(payload)
    monkeypatch.setattr(tree, 'sync', sync)
    monkeypatch.setattr(app.http, 'bulk_upsert_global_commands', clear)
    app._connection._guilds = {1: SimpleNamespace(id=1)}

    async def go():
        await app.on_ready()
        await app.on_ready()
        await app.on_guild_join(SimpleNamespace(id=2))
    asyncio.run(go())
    assert synced == [(1, 13), (2, 13)] and cleared == [[]]


def test_only_the_owner_can_restart(client, monkeypatch):
    request = client.folder / 'state/restart'
    stranger = User(2, 'K11MY')   # copying the name does not help
    assert 'Only the owner' in client.run('restart', stranger)['content']
    k = client.run('restart')
    assert k['ephemeral'] and '**1 online** will be disconnected: Alex' in text(k)
    client.press(k, 'Restart now', stranger)
    assert not request.exists()
    assert 'Nothing was restarted' in text(client.press(k, 'Cancel')) and not request.exists()
    assert 'Restarting' in client.press(client.run('restart'), 'Restart now')['embed'].title and request.read_text() == 'now'
    assert 'countdown of 5 minutes' in text(client.press(client.run('restart'), 'Warn players')) and request.read_text() == 'warn'
    client.status(state='backup', answers=False)
    assert 'backup' in client.run('restart')['content']
    client.status(uptime=60)
    assert 'only a few minutes ago' in client.run('restart')['content']
    client.status(state='inactive', answers=False)
    k = client.run('restart')
    assert 'Nobody is online' in text(k) and len(k['view'].children) == 2   # nobody to warn


MOD = {'name': 'spark', 'side': 'server', 'old': '1', 'new': '2', 'link': 'https://modrinth.com/mod/spark/version/x'}
CREATE = MOD | {'name': 'create', 'side': 'both'}


def test_choosing_updates_to_test(client):
    news, wish, stranger = client.folder / 'status/updates.json', client.folder / 'state/update', User(2, 'K11MY')
    write = lambda mods, neo=None: news.write_text(json.dumps({'time': time.time(), 'neoforge': neo, 'mods': mods, 'unchecked': 0}))
    asked = lambda: json.loads(wish.read_text())
    assert 'Only the owner' in client.run('update', stranger)['content']
    assert 'every six hours' in text(client.run('update'))
    write([])
    k = client.run('update')
    assert 'nothing to install' in text(k) and 'view' not in k
    write([CREATE, MOD], {'old': '7', 'new': '8'})
    k = client.run('update')
    assert k['ephemeral'] and '[create](https://' in text(k) and '1 → 2 📦' in text(k) and 'NeoForge: 7 → 8' in text(k)
    client.press(k, 'Test these', stranger)
    assert not wish.exists()
    assert 'Nothing was changed' in text(client.press(k, 'Cancel')) and not wish.exists()
    assert 'private message' in text(client.press(k, 'Test these'))
    assert asked() == {'do': 'test', 'mods': ['create', 'spark']}   # NeoForge only if asked for
    k = client.run('update')
    client.press(k, 'menu', pick='neoforge')
    client.press(k, 'Test these')
    assert asked() == {'do': 'test', 'mods': ['neoforge']}
    write([], {'old': '7', 'new': '8'})
    wish.unlink()
    assert 'Choose something' in client.press(client.run('update'), 'Test these')['content'] and not wish.exists()
    write([CREATE | {'name': f'a-rather-long-mod-name-{i}', 'link': 'https://modrinth.com/' + 'x' * 150} for i in range(40)], {'old': '7', 'new': '8'})
    k = client.run('update')
    assert len(text(k)) <= 4000 and len(next(c for c in k['view'].children if not hasattr(c, 'label')).options) == 25


def test_installing_what_was_tested(client):
    wish, stranger = client.folder / 'state/update', User(2, 'K11MY')
    (client.folder / 'status/updates.json').write_text(json.dumps({'time': time.time(), 'neoforge': None, 'mods': [MOD], 'unchecked': 0}))
    test = lambda state, pack=8: (client.folder / 'status/update-test.json').write_text(json.dumps({'state': state, 'time': time.time(), 'since': time.time(), 'pack': pack, 'mods': [CREATE]}))
    test('testing')
    k = client.run('update')
    assert 'still testing' in k['embed'].title and not any(getattr(c, 'label', '') == 'Install now' for c in k['view'].children)
    assert 'Which updates' in client.press(k, 'Choose again')['embed'].title
    test('failed')
    assert 'Which updates' in client.run('update')['embed'].title
    test('passed')
    k = client.run('update')
    assert 'pack version 8' in text(k) and '**1 online:** Alex' in text(k) and 'countdown of 5 minutes' in text(k)
    client.press(k, 'Install now', stranger)
    assert not wish.exists()
    assert 'old ones are put back' in text(client.press(k, 'Install now')) and json.loads(wish.read_text()) == {'do': 'install'}
    test('passed', None)
    client.status(state='inactive', answers=False)
    assert 'do not need to change' in text(client.run('update')) and 'Nobody is online' in text(client.run('update'))
    client.status(state='backup', answers=False)
    assert 'backup is running' in client.run('update')['content']
    client.status()
    (client.folder / 'status/update-result.json').write_text(json.dumps({'time': time.time(), 'state': 'running', 'text': ''}))
    assert 'already' in client.run('update')['content'] and 'An update' in client.run('restart')['content']


def test_an_update_nobody_picks_up_is_withdrawn(client, monkeypatch):
    (client.folder / 'status/updates.json').write_text(json.dumps({'time': time.time(), 'neoforge': None, 'unchecked': 0, 'mods': [MOD]}))
    real, edits = asyncio.sleep, []
    monkeypatch.setattr(slash.asyncio, 'sleep', lambda s: real(0))

    async def go():
        ask, click = Interaction(User(1, 'Al')), Interaction(User(1, 'Al'))
        await client.tree.get_command('update').callback(ask)

        async def edit(embed):
            edits.append(embed.title)
        click.edit_original_response = edit
        await next(c for c in ask.sent['view'].children if getattr(c, 'label', None) == 'Test these').callback(click)
        assert (client.folder / 'state/update').exists()
        await client.app.following
    asyncio.run(go())
    assert 'No update' in edits[0] and not (client.folder / 'state/update').exists()


def test_the_owner_comes_from_discord(client):
    from types import SimpleNamespace
    del client.app.owners

    async def info():
        return SimpleNamespace(team=None, owner=SimpleNamespace(id=77))
    client.app.application_info = info
    assert 'Only the owner' in client.run('restart')['content'] and client.run('restart', User(77, 'x'))['view']


@pytest.mark.parametrize(('taken', 'uptime', 'title'), [(True, 30, 'is back'), (False, 4000, 'No restart'), (True, 4000, 'Not back yet')])
def test_restart_is_followed_to_the_end(client, monkeypatch, taken, uptime, title):
    """Runs ten minutes of waiting in no time, with a clock that only moves when the bot sleeps."""
    clock, edits, real = [time.time()], [], asyncio.sleep

    async def sleep(seconds):
        clock[0] += seconds
        if taken:
            (client.folder / 'state/restart').unlink(missing_ok=True)
        client.status(time=clock[0], uptime=uptime)
        await real(0)
    monkeypatch.setattr(slash, 'time', SimpleNamespaceTime(clock))
    monkeypatch.setattr(slash.asyncio, 'sleep', sleep)

    async def go():
        ask = Interaction(User(1, 'Al'))
        await client.tree.get_command('restart').callback(ask)
        click = Interaction(User(1, 'Al'))

        async def edit(embed):
            edits.append(embed.title)
        click.edit_original_response = edit
        await ask.sent['view'].children[0].callback(click)
        await client.app.following
    asyncio.run(go())
    assert len(edits) == 1 and title in edits[0] and not (client.folder / 'state/restart').exists()


class SimpleNamespaceTime:
    def __init__(self, clock):
        self.time = lambda: clock[0]


def test_lookups(client):
    assert '**Alex**, for 2h 5m' in text(client.run('who'))
    assert text(client.run('deaths')).splitlines()[0] == r'🥇 **Bo\_b**: 9'
    assert '1h 23m' in text(client.run('playtime'))
    assert 'Stone Age' in text(client.run('achievements', player='alex'))
    assert client.run('player', player='nobody')['ephemeral']
    assert client.run('player', player='ALEX')['embed'].title == 'Alex'
    for key in slash.TOP:
        assert client.run('top', what=app_commands.Choice(name='x', value=key))['embed'].description


@pytest.mark.parametrize(('now', 'title'), [({}, 'running'), ({'answers': False, 'uptime': 9}, 'starting'), ({'answers': False}, 'not answering'), ({'state': 'inactive', 'answers': False}, 'is off'),
                                            ({'state': 'backup', 'answers': False}, 'Backing up'), ({'time': 1}, 'Unknown')])
def test_status_titles(client, now, title):
    client.status(**now)
    assert title in client.run('status')['embed'].title


def test_missing_files_do_not_break_commands(client):
    for f in ('status.json', 'games.json'):
        (client.folder / 'status' / f).unlink()
    assert 'Unknown' in client.run('status')['embed'].title
    assert 'not running' in text(client.run('who'))
    assert client.run('whereisthis')['content'] and client.run('playerdle')['content'] and client.run('games')['embed']


def test_where_win_survives_a_restart(client):
    k = client.run('whereisthis')
    assert k['ephemeral'] and '**5** guesses' in text(k) and '100' not in text(k).split('Explored')[0]
    assert 'whole numbers' in client.guess(k, 'abc', 5)['content']
    k = client.guess(k, 1000, -200)
    assert 'about 900 blocks off, go ⬅️' in text(k)
    client.restart()
    k = client.guess(client.run('whereisthis'), 150, '−200')
    assert 'found it' in text(k) and '4 points' in text(k)
    shared = client.press(k, 'Share')
    assert '2/5' in shared and '100' not in shared
    assert client.scores()['people']['1']['points'] == 4


def test_where_stops_after_five_guesses(client):
    first = k = client.run('whereisthis')
    for _ in range(5):
        k = client.guess(k, 5000, 5000)
    assert 'X 100, Z -200' in text(k) and 'X/5' in client.press(k, 'Share')
    client.guess(first, 100, -200)
    assert client.scores()['people']['1'] == {'points': 0, 'games': 1, 'streak': 1, 'last': 5, 'name': 'Al'}


def test_playerdle(client):
    first = client.run('playerdle')
    assert 'c1' in text(first) and 'c2' not in text(first)
    assert next(c for c in first['view'].children if getattr(c, 'label', None) == 'Lock in').disabled
    k = client.press(first, 'Another')
    client.press(first, 'Another')   # a double click must not cost a second clue
    assert 'c2' in text(k) and '**4 points**' in text(k)
    k = client.press(k, 'menu', pick='Alex')
    done = client.press(k, 'Lock in Alex')
    client.press(k, 'Lock in Alex')
    assert 'Correct' in text(done) and client.scores()['people']['1']['points'] == 4
    assert 'Alex' not in client.press(done, 'Share')
    bo = User(2, 'Bo')
    lost = client.press(client.press(client.run('playerdle', bo), 'menu', bo, pick='Bo_b'), 'Lock in Bo_b', bo)
    assert 'It was Alex' in text(lost) and client.scores()['people']['2']['points'] == 0


def test_games_change_exactly_at_midnight(client, monkeypatch):
    import datetime
    from zoneinfo import ZoneInfo
    clock = []

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[-1].astimezone(tz)
    monkeypatch.undo()
    monkeypatch.setattr(games, 'ZONE', ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(games.datetime, 'datetime', Clock)
    (client.folder / 'status/next.json').write_text(json.dumps(PUZZLE | {'day': '2026-12-31', 'number': 6, 'where': None}))
    clock.append(datetime.datetime(2026, 12, 30, 12, 59, 59, 999999, datetime.UTC))
    late = client.run('whodidmore')
    assert '#5' in late['embed'].title
    clock.append(datetime.datetime(2026, 12, 30, 13, 0, 0, 0, datetime.UTC))
    assert '#6' in client.run('whodidmore')['embed'].title and 'has ended' in client.press(late, 'Alex')['content']
    clock.append(datetime.datetime(2026, 12, 31, 13, 0, 0, 0, datetime.UTC))   # nothing was prepared: never show yesterday's
    assert 'in a minute' in client.run('whodidmore')['content'] and 'in a minute' in client.run('playerdle')['content']


def test_who_did_more(client):
    first = k = client.run('whodidmore')
    assert k['ephemeral'] and 'Round 1 of 5' in text(k) and '1,000' not in text(k)
    k = client.press(k, 'Bo_b')
    again = client.press(first, 'Alex')   # an old button must not answer the next round
    assert text(again) == text(k) and 'Round 2 of 5' in text(k) and r'**Bo\_b 1,000**, Alex 5' in text(k)
    k = client.press(k, 'Alex')
    assert '❌ `2.`' in text(k) and r'**Bo\_b 1,001 blocks**, Alex 5 blocks' in text(k)
    client.restart()
    k = client.run('whodidmore')
    for _ in range(3):
        k = client.press(k, 'Bo_b')
    assert '4 of 5' in text(k) and client.scores()['people']['1']['points'] == 4
    shared = client.press(k, 'Share')
    assert '🟩🟥🟩🟩🟩 4/5' in shared and 'Bo' not in shared
    client.puzzle(PUZZLE | {'number': 6, 'more': None})
    assert 'has ended' in client.press(first, 'Alex')['content'] and 'no questions' in client.run('whodidmore')['content']


def test_next_day_streaks_and_recap(client):
    old = client.run('whereisthis')
    client.guess(old, 100, -200)
    client.puzzle(PUZZLE | {'number': 6, 'who': None})
    assert 'has ended' in client.guess(old, 1, 1)['content'] and 'no Playerdle' in client.run('playerdle')['content']
    client.guess(client.run('whereisthis'), 100, -200)
    assert '10 points in 2 games, 🔥 2 days' in text(client.run('games'))
    assert '**Al** 5' in client.bot.games_today()
    client.puzzle(PUZZLE | {'number': 9})
    assert '🔥' not in text(client.run('games')) and client.bot.games_today() is None


@pytest.mark.parametrize(('x', 'z', 'arrow'), [(0, 500, '⬆️'), (-500, 500, '↗️'), (-500, 0, '➡️'), (-500, -500, '↘️'), (0, -500, '⬇️'), (500, -500, '↙️'), (500, 0, '⬅️'), (500, 500, '↖️')])
def test_arrows_point_at_the_answer(x, z, arrow):
    assert games.judge(x, z, {'x': 0, 'z': 0})[1] == arrow
