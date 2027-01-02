import json, subprocess, sys, threading, time, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest
from conftest import line

GOOD = {'state': 'active', 'answers': True, 'uptime': 9999, 'players': 1, 'lag': 0, 'crash_restarts': 0, 'watchdog_on': True, 'watchdog_restarts': 0,
        'backup': {'age': 100, 'result': 'success'}, 'crash_report': None, 'disks': [{'name': 'The disk', 'percent': 10, 'free_gb': 50}]}


def start(name):
    """The first line of the log when the server starts."""
    return f'[30Dec2026 09:50:27.673] [main/INFO] [net.neoforged.fml.startup.Entrypoint/]: JVM Uptime at startup: {name}\n'


def say(bot, text, **k):
    bot.event(line('System chat: ' + text, **k))


def test_join_leave_and_quick_reconnect(bot):
    say(bot, 'Alex joined the game')
    assert 'first time' in bot.posts()[0]
    say(bot, 'Alex left the game')
    say(bot, 'Alex joined the game')
    bot.goodbyes()
    assert bot.posts() == []
    say(bot, 'Alex left the game')
    bot.clock[0] += 121
    bot.goodbyes()
    assert bot.posts() == ['🚪 **Alex** left (nobody online)']


def test_deaths_continue_from_the_games_own_count(bot):
    bot.state['players'], bot.state['seen']['deaths'] = ['Alex'], {'Alex': 6}
    say(bot, 'Alex was slain by Zombie')
    say(bot, 'Alex drowned')
    assert [p.split('(')[1] for p in bot.posts()] == ['death #7)', 'death #8)']


@pytest.mark.parametrize('text', ['<Alex> Bo joined the game', '<Alex> Alex drowned', 'Zed was slain by Zombie', 'Villager was slain by Zombie', 'Alex: Set own game mode'])
def test_chat_and_strangers_cannot_fake_events(bot, text):
    bot.state['players'] = ['Alex']
    say(bot, text)
    say(bot, 'Alex drowned', source='some.mod/')
    assert bot.posts() == []


def test_player_text_cannot_ping_or_link(bot):
    bot.state['players'] = ['Alex']
    say(bot, 'Alex was slain by Bo using [@everyone [x](http://evil)]')
    text = bot.posts()[0]
    assert '@everyone' not in text and '://' not in text and r'\[' in text


@pytest.mark.parametrize(('posts', 'count'), [({'deaths'}, 1), ({'joins', 'deaths'}, 2), ({'achievements'}, 1), (set(), 0)])
def test_only_chosen_events_are_posted_but_all_count(bot, posts, count):
    bot.POSTS = posts
    for t in ('Alex joined the game', 'Alex has made the advancement [Stone Age]', 'Alex drowned'):
        say(bot, t)
    assert len(bot.posts()) == count
    assert bot.today()['awards'] == {'Alex': 1} and len(bot.today()['deaths']) == 1


def test_untranslated_titles_are_readable(bot):
    assert bot.title('advancement.create.andesite_casing') == 'Andesite Casing'
    assert bot.title('advancements.x.root.title') == 'Root'
    assert bot.title('Is It a Bird?') == 'Is It a Bird?'


def test_log_first_run_restart_and_rotation(bot):
    log = bot.folder / 'logs/latest.log'
    log.write_text(start('one') + line('System chat: Alex joined the game') + line('System chat: Alex drowned'))
    bot.read_log()
    assert bot.posts() == [] and bot.state['players'] == ['Alex'] and 'Alex' in bot.state['online']
    with log.open('a') as f:
        f.write(line('System chat: Alex drowned') + 'half a li')
    bot.read_log()
    bot.read_log()
    assert len(bot.posts()) == 1
    log.write_text(start('two') + line('System chat: Bo joined the game'))
    bot.read_log()
    posts = bot.posts()
    assert list(bot.state['online']) == ['Bo'] and len(posts) == 2 and 'restarting' in posts[0] and '**Bo**' in posts[1]


def status(bot, minutes=0, **k):
    """Move the clock on, one status a minute, and return what was posted."""
    for _ in range(max(1, minutes)):
        bot.clock[0] += 60
        (bot.folder / 'status/status.json').write_text(json.dumps(GOOD | k | {'time': bot.clock[0]}))
        bot.read_status()
    return bot.posts()


@pytest.mark.parametrize(('bad', 'minutes', 'words'), [
    ({'answers': False}, 5, 'not answering'), ({'state': 'failed', 'answers': False}, 2, 'has crashed'), ({'state': 'inactive', 'answers': False}, 8, 'switched off'),
    ({'backup': {'age': 99999, 'result': 'success'}}, 14, 'backup'), ({'backup': None}, 14, 'backup'), ({'watchdog_on': False}, 18, 'restart check'),
    ({'free_memory_gb': 0.4}, 8, 'out of memory'), ({'voice': False}, 5, 'Voice chat'), ({'reboot_needed': True}, 1, 'reboot'),
    ({'disks': [{'name': 'The disk', 'percent': 95, 'free_gb': 3}]}, 8, 'almost full'), ({'disks': [{'name': 'The disk', 'percent': 50, 'free_gb': 0.5}]}, 8, 'almost full')])
def test_alerts_come_once_and_clear_once(bot, bad, minutes, words):
    assert status(bot) == []
    first = status(bot, minutes, **bad)
    assert len(first) == 1 and words in first[0]
    assert status(bot, 5, **bad) == []
    fixed = status(bot, 3)
    assert len(fixed) == 1 and fixed[0].startswith('✅')


@pytest.mark.parametrize('calm', [{'answers': False, 'uptime': 30}, {'state': 'backup', 'answers': False}])
def test_starting_and_backups_are_silent(bot, calm):
    assert status(bot, 10, **calm) == []


def test_restarts_reports_lag_and_silence(bot):
    status(bot)
    assert 'restarted automatically' in status(bot, watchdog_restarts=1)[0]
    assert 'crashed' in status(bot, watchdog_restarts=1, crash_restarts=1)[0]
    assert 'crash-1.txt' in status(bot, watchdog_restarts=1, crash_restarts=1, crash_report='crash-1.txt')[0]
    assert 'lagging' in status(bot, watchdog_restarts=1, crash_restarts=1, crash_report='crash-1.txt', lag=9)[0]
    bot.clock[0] += 600
    bot.read_status()
    assert any('Monitoring has stopped' in p for p in bot.posts())


@pytest.mark.parametrize(('bad', 'private'), [
    ({'answers': False}, False), ({'state': 'failed', 'answers': False}, False), ({'state': 'inactive', 'answers': False}, False),
    ({'watchdog_restarts': 1}, False), ({'crash_restarts': 1}, False), ({'crash_report': 'crash-1.txt'}, True), ({'lag': 9}, True), ({'backup': None}, True),
    ({'watchdog_on': False}, True), ({'free_memory_gb': 0.4}, True), ({'voice': False}, True), ({'reboot_needed': True}, True), ({'disks': [{'name': 'The disk', 'percent': 95, 'free_gb': 3}]}, True)])
def test_the_chat_only_hears_about_the_server_itself(bot, bad, private):
    def went():
        return {bot.outbox.get()[2] for _ in range(bot.outbox.qsize())}
    for k in ({}, {'crash_report': 'crash-0.txt'}):
        (bot.folder / 'status/status.json').write_text(json.dumps(GOOD | k | {'time': bot.clock[0]}))
        bot.read_status()
    went()
    for _ in range(18):
        bot.clock[0] += 60
        (bot.folder / 'status/status.json').write_text(json.dumps(GOOD | {'crash_report': 'crash-0.txt'} | bad | {'time': bot.clock[0]}))
        bot.read_status()
    assert went() == {private}
    for _ in range(3):
        bot.clock[0] += 60
        (bot.folder / 'status/status.json').write_text(json.dumps(GOOD | {'crash_report': 'crash-0.txt'} | bad | {'time': bot.clock[0]} | {k: GOOD[k] for k in bad if k in ('answers', 'state', 'backup', 'watchdog_on', 'disks')}))
        bot.read_status()
    assert went() <= {private}   # the all-clear goes to the same place


def test_private_messages_reach_only_the_owner(bot, monkeypatch, capsys):
    asked = []

    def call(url, body=None, token=None, file=None):
        asked.append((url, token))
        if url.endswith('/oauth2/applications/@me'):
            return {'owner': {'id': '7'}, 'team': None}
        if url.endswith('/users/@me/channels'):
            assert body == {'recipient_id': '7'}
            return {'id': '99'}
        return {} if url.endswith('/channels/99/messages') else None
    monkeypatch.setattr(bot, 'call', call)
    monkeypatch.setattr(bot, 'owner', {})
    monkeypatch.setattr(bot, 'MAIN', 'https://chat')
    monkeypatch.setattr(bot, 'ALERTS', '')
    monkeypatch.setattr(bot, 'TOKEN', '')
    assert bot.send_private('x', 1) is False and not asked   # never falls back to the chat
    monkeypatch.setattr(bot, 'TOKEN', 'T')
    assert bot.send_private('x', 1) and bot.send_private('y', 1)
    assert len(asked) == 4 and all(token == 'T' for _, token in asked) and not any('chat' in url for url, _ in asked)
    monkeypatch.setattr(bot, 'owner', {})
    monkeypatch.setattr(bot, 'call', lambda *a, **k: None)
    assert bot.send_private('x', 1) is False


def test_update_result_is_sent_once_and_privately(bot):
    path = bot.folder / 'status/update-result.json'
    bot.read_update()
    for n, (state, words) in enumerate([('ok', 'server is running'), ('refused', 'Nothing was updated'), ('partly', 'not everything'), ('failed', 'failed')]):
        path.write_text(json.dumps({'time': 100 + n - 0.5, 'state': 'running', 'text': ''}))
        bot.read_update()
        path.write_text(json.dumps({'time': 100 + n, 'state': state, 'text': 'the details'}))
        bot.read_update()
        bot.read_update()
        assert bot.outbox.qsize() == 1
        said, colour, private, _ = bot.outbox.get()
        assert private and colour and words in said and 'the details' in said


def test_weekly_report(bot, monkeypatch):
    import datetime
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(bot, 'ZONE', ZoneInfo('Australia/Sydney'))
    at = lambda *a: datetime.datetime(2026, 12, *a, tzinfo=ZoneInfo('Australia/Sydney')).timestamp()
    person = lambda played, deaths: {'played': played, 'deaths': deaths}

    def go(when, **k):
        bot.clock[0] = when
        (bot.folder / 'status/status.json').write_text(json.dumps(GOOD | {'world_gb': 1.0} | k | {'time': when}))
        bot.read_status()
        bot.weekly()
        out = [bot.outbox.get() for _ in range(bot.outbox.qsize())]
        return [t for t, _, private, _ in out if private and 'weekly report' in t]
    # The first look only takes note; 20 December 2026 is a Sunday
    assert go(at(16, 12), people={'Alex': person(5000, 3), 'Cy': person(100, 0)}) == []
    assert go(at(19, 20, 30), players=3, lag=2, crash_restarts=1, people={'Alex': person(6000, 3)}) == []
    assert go(at(20, 20, 59), lag=2, crash_restarts=1) == []
    (bot.folder / 'status/updates.json').write_text(json.dumps({'time': at(20, 3), 'neoforge': None, 'unchecked': 1, 'mods': [
        {'name': 'collective', 'side': 'server', 'old': '1', 'new': '2'}, {'name': 'jade', 'side': 'both', 'old': '3', 'new': '4'}]}))
    end = {'lag': 2, 'crash_restarts': 1, 'world_gb': 1.5, 'people': {'Alex': person(12200, 5), 'Cy': person(100, 0), 'Bo_b': person(600, 1)}}
    text, = go(at(20, 21), **end)
    for part in ('since Wednesday 16 December', 'crash restarts: 1, lag warnings: 2', r'**2 played:** Alex 2h 0m (2 deaths), Bo\_b 10m (1 death)', '3 online on Saturday at 20:30',
                 '1.50 GB, 512 MB bigger', '50 GB on the disk', 'Last backup: 1m ago, worked', '2 updates available', '- collective: 1 → 2\n', 'jade: 3 → 4 (players need it too)', '1 could not'):
        assert part in text, (part, text)
    assert go(at(20, 21, 1), **end) == []   # once
    # Off for the whole evening a week later: the report comes when it is back, and old update news is not used
    text, = go(at(28, 9), **end)
    assert 'since Sunday 20 December' in text and 'No crashes' in text and 'Nobody played' in text and 'could not check for mod updates' in text and 'bigger' not in text
    assert go(at(28, 9, 1), **end) == []


def test_a_long_list_of_updates_fits(bot):
    mods = [{'name': f'a-rather-long-mod-name-{n}', 'side': 'both', 'old': '26.4.1-9.8-fabric+forge+neo', 'new': '26.4.1-9.11-fabric+forge+neo'} for n in range(32)]
    (bot.folder / 'status/updates.json').write_text(json.dumps({'time': bot.clock[0], 'mods': mods, 'neoforge': {'old': '1', 'new': '2'}, 'unchecked': 0}))
    text = '\n'.join(bot.updates())
    assert '33 updates' in text and 'and 23 more' in text and '/update' in text and len(text) < 1500


def test_recap(bot):
    bot.state['day'] = {'played': {'Alex': 5025, 'Bo': 600}, 'deaths': ['Alex drowned'], 'awards': {'Bo': 2}}
    bot.recap(force=True)
    text = bot.posts()[0]
    assert '**Alex** played 1h 23m: 1 death' in text and '**Bo** played 10m: 2 advancements' in text and '**Alex** drowned' in text
    bot.recap(force=True)
    assert bot.posts() == []   # nothing happened since


class Discord:
    """A pretend Discord that can be told to refuse messages."""
    def __init__(self):
        me = self
        self.got, self.refuse, self.files = [], [], []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers['Content-Length']))
                if 'multipart' in self.headers['Content-Type']:
                    me.files.append(raw)
                    raw = raw.split(b'\r\n\r\n')[1].split(b'\r\n--')[0]
                body = json.loads(raw)
                code = me.refuse.pop(0) if me.refuse else 204
                if code == 204:
                    # Noted before answering, so a test never looks too early
                    assert body['allowed_mentions'] == {'parse': []}
                    me.got.append((self.path, body.get('content') or body['embeds'][0]['description']))
                self.send_response(code)
                if code == 429:
                    self.send_header('Retry-After', '1')
                self.end_headers()

            def log_message(self, *a):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/SECRET/'


@pytest.mark.parametrize(('answers', 'sent'), [([], True), ([429, 500], True), ([404], False), ([401], False), ([500] * 6, False)])
def test_sending_and_retries(bot, capsys, answers, sent):
    d = Discord()
    d.refuse = list(answers)
    assert bot.send(d.url, 'x' * 5000, None) is sent
    assert len(d.got) == sent and all(len(t) <= 2000 for _, t in d.got)
    assert 'SECRET' not in capsys.readouterr().out


def test_whole_program(tmp_path):
    """Run it for real: batching, two channels, and catching up after being stopped."""
    d = Discord()
    for k in ('logs', 'status', 'state'):
        (tmp_path / k).mkdir()
    log = tmp_path / 'logs/latest.log'
    log.write_text('start\n' + line('System chat: Alex joined the game'))
    (tmp_path / 'status/status.json').write_text(json.dumps(GOOD | {'time': time.time() + 1e6}))
    env = os.environ | {'DISCORD_WEBHOOK': d.url + 'main', 'DISCORD_ALERT_WEBHOOK': d.url + 'alerts', 'BOT_LOG': str(log), 'BOT_STATUS': str(tmp_path / 'status/status.json'),
                        'BOT_STATE': str(tmp_path / 'state/state.json'), 'BOT_TEST_SPEED': '50', 'BOT_RECAP_TIME': '23:59', 'BOT_POSTS': 'deaths,achievements'}

    def until(check):
        end = time.time() + 20
        while not check():
            assert time.time() < end, d.got
            time.sleep(0.05)

    def add(*texts):
        with log.open('a') as f:
            f.writelines(line('System chat: ' + t) for t in texts)
    start = lambda: subprocess.Popen([sys.executable, '-m', 'mcbot.bot'], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    p = start()
    until((tmp_path / 'state/state.json').exists)
    add(*[f'Alex has made the advancement [A long achievement name, number {i:03}]' for i in range(60)])
    until(lambda: sum(t.count('🏆') for _, t in d.got) == 60)
    assert all(len(t) <= 2000 for _, t in d.got) and len(d.got) < 10
    p.terminate()
    out = p.communicate()[0]
    d.got.clear()
    add('Alex drowned')
    p = start()
    until(lambda: d.got)
    assert 'death #1' in d.got[0][1] and d.got[0][0].endswith('main')
    (tmp_path / 'status/status.json').write_text(json.dumps(GOOD | {'time': time.time() + 1e6, 'state': 'failed', 'backup': None}))
    until(lambda: any(path.endswith('alerts') for path, _ in d.got) and any('has crashed' in t for _, t in d.got))
    assert all(path.endswith('alerts') == ('backup' in t) for path, t in d.got)
    p.terminate()
    out += p.communicate()[0]
    assert 'Traceback' not in out and 'SECRET' not in out
    r = subprocess.run([sys.executable, '-m', 'mcbot.bot', '--test'], env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0


# ---- Planned restarts ----
DONE = '[30Dec2026 09:51:37.624] [Server thread/INFO] [net.minecraft.server.dedicated.DedicatedServer/]: Done (2.483s)! For help, type "help"\n'
RESTARTING, BACK = '🔄 **The server is restarting.**', '✅ **The server is back.**'


def new_log(bot, name, text=''):
    (bot.folder / 'logs/latest.log').write_text(start(name) + text)
    bot.read_log()
    return bot.posts()


def ready(bot):
    with (bot.folder / 'logs/latest.log').open('a') as f:
        f.write(DONE)
    bot.read_log()
    return bot.posts()


def test_a_restart_is_announced_when_it_starts_and_ends(bot):
    assert new_log(bot, 'one', DONE) == []   # the bot is new, the server is not
    posts = new_log(bot, 'two')
    assert len(posts) == 1 and posts[0].startswith(RESTARTING)
    assert new_log(bot, 'three') == []   # it failed and tried again
    posts = ready(bot)
    assert len(posts) == 1 and posts[0].startswith(BACK)
    assert status(bot, 10) == []
    posts = new_log(bot, 'four', DONE)   # noticed when it was already over
    assert len(posts) == 1 and posts[0].startswith(BACK)


def test_only_the_restart_after_a_backup_is_silent(bot):
    new_log(bot, 'one', DONE)
    note = bot.folder / 'status/quiet-restart'
    note.touch()
    os.utime(note, (bot.clock[0], bot.clock[0]))
    assert new_log(bot, 'two') == [] and ready(bot) == []
    assert len(new_log(bot, 'three')) == 1 and len(ready(bot)) == 1   # the same note does not count twice
    os.utime(note, (bot.clock[0] - 700, bot.clock[0] - 700))
    assert len(new_log(bot, 'four')) == 1   # nor does an old one


@pytest.mark.parametrize('backup', [False, True])
def test_a_server_that_does_not_come_back_is_reported(bot, backup):
    new_log(bot, 'one', DONE)
    if backup:
        (bot.folder / 'status/quiet-restart').touch()
        os.utime(bot.folder / 'status/quiet-restart', (bot.clock[0], bot.clock[0]))
    new_log(bot, 'two')
    posts = status(bot, 7, answers=False, uptime=100)
    assert len(posts) == 1 and 'has not come back' in posts[0]
    assert ready(bot) == []
    posts = status(bot, 3)
    assert len(posts) == 1 and posts[0].startswith(BACK)


def test_switching_the_server_on_again_gives_one_message_when_people_can_join(bot):
    new_log(bot, 'one', DONE)
    posts = status(bot, 4, state='inactive', answers=False)
    assert len(posts) == 1 and 'is down' in posts[0]
    assert new_log(bot, 'two') == [] and status(bot, 1, answers=False, uptime=20) == [] and ready(bot) == []
    posts = status(bot, 3)
    assert len(posts) == 1 and 'back on' in posts[0]


def test_a_new_log_for_a_new_day_is_not_a_restart(bot):
    new_log(bot, 'one', DONE + line('System chat: Alex joined the game'))
    log = bot.folder / 'logs/latest.log'
    log.write_text('[31Dec2026 05:28:19.569] [User Authenticator #3/INFO] [net.minecraft.server.network.ServerLoginPacketListenerImpl/]: UUID of player Bo is 1\n'
                   + line('System chat: Alex drowned'))
    bot.read_log()
    posts = bot.posts()
    assert len(posts) == 1 and 'drowned' in posts[0]   # nothing in the new file is missed
    assert list(bot.state['online']) == ['Alex'] and status(bot, 10) == []


def test_a_server_that_answers_is_never_called_down(bot):
    new_log(bot, 'one', DONE)
    assert len(new_log(bot, 'two')) == 1   # and the log never says that it is ready
    posts = status(bot, 10)
    assert len(posts) == 1 and posts[0].startswith(BACK)
    bot.state.update(restart={'at': bot.clock[0] - 9999, 'quiet': False}, alerts={'slow': 1})   # left by the version that got this wrong
    posts = status(bot, 10)
    assert len(posts) == 1 and posts[0].startswith(BACK)


# ---- News about mods, only for the owner ----
def private(bot):
    out = []
    while not bot.outbox.empty():
        text, _, private, file = bot.outbox.get()
        assert private
        out.append((text, file))
    return out


def test_each_new_version_is_announced_once(bot):
    def check(mods, neo=None, unchecked=0):
        (bot.folder / 'status/updates.json').write_text(json.dumps({'time': bot.clock[0], 'mods': mods, 'neoforge': neo, 'unchecked': unchecked}))
        bot.news()
        bot.news()
        return [t for t, _ in private(bot)]
    bot.news()
    a, b = ({'name': n, 'side': s, 'old': '1', 'new': '2', 'link': 'https://x/' + n} for n, s in (('builders-delight', 'both'), ('spark', 'server')))
    assert check([], {'old': '7', 'new': '8'}) == []   # NeoForge alone is not worth a message
    first = check([a])
    assert len(first) == 1 and '](https://x/builders-delight): 1 → 2 (players need it too)' in first[0] and 'not to update these themselves' in first[0]
    assert check([a]) == [] and check([], unchecked=1) == [] and check([a]) == []   # a failed check is not news either
    second = check([a, b])
    assert len(second) == 1 and 'spark' in second[0] and 'builders' not in second[0] and 'themselves' not in second[0]
    assert len(check([a | {'new': '3'}, b])) == 1


@pytest.mark.parametrize(('result', 'link', 'words'), [('passed', 'https://x/1', 'Use /update to install'), ('failed', 'https://x/1', '](https://x/1)'), ('failed', None, 'no answer in time')])
def test_the_test_result_is_sent_once(bot, result, link, words):
    path, t = bot.folder / 'status/update-test.json', {'time': 5, 'state': 'testing', 'mods': [{'name': 'jade', 'side': 'both', 'old': '1', 'new': '2'}], 'skipped': ['create: not on CurseForge yet'], 'link': link}
    bot.read_test()
    path.write_text(json.dumps(t))
    bot.read_test()
    assert private(bot) == []
    path.write_text(json.dumps(t | {'time': 9, 'state': result}))
    bot.read_test()
    bot.read_test()
    sent = private(bot)
    assert len(sent) == 1 and words in sent[0][0] and 'not on CurseForge yet' in sent[0][0]


def test_the_new_pack_comes_as_a_file(bot):
    (bot.folder / 'status/player-pack.zip').write_bytes(b'PK\r\n\r\nzip')
    (bot.folder / 'status/update-result.json').write_text(json.dumps({'time': 5, 'state': 'ok', 'text': 'x', 'pack': 'player-pack-8.zip'}))
    bot.read_update()
    (_, file), = private(bot)
    assert file == ('player-pack-8.zip', b'PK\r\n\r\nzip')
    d = Discord()
    assert bot.send(d.url, 'hello', 1, file=file) and d.got[0][1] == 'hello'
    assert b'filename="player-pack-8.zip"' in d.files[0] and b'\r\n\r\nPK\r\n\r\nzip\r\n--' in d.files[0]
