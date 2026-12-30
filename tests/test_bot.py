import json, subprocess, sys, threading, time, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest
from conftest import line

GOOD = {'state': 'active', 'answers': True, 'uptime': 9999, 'players': 1, 'lag': 0, 'crash_restarts': 0, 'watchdog_on': True, 'watchdog_restarts': 0,
        'backup': {'age': 100, 'result': 'success'}, 'crash_report': None, 'disks': [{'name': 'The disk', 'percent': 10, 'free_gb': 50}]}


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
    log.write_text('start one\n' + line('System chat: Alex joined the game') + line('System chat: Alex drowned'))
    bot.read_log()
    assert bot.posts() == [] and bot.state['players'] == ['Alex'] and 'Alex' in bot.state['online']
    with log.open('a') as f:
        f.write(line('System chat: Alex drowned') + 'half a li')
    bot.read_log()
    bot.read_log()
    assert len(bot.posts()) == 1
    log.write_text('start two\n' + line('System chat: Bo joined the game'))
    bot.read_log()
    assert list(bot.state['online']) == ['Bo'] and len(bot.posts()) == 1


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
    ({'watchdog_on': False}, True), ({'disks': [{'name': 'The disk', 'percent': 95, 'free_gb': 3}]}, True)])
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

    def call(url, body=None, token=None):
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
        self.got, self.refuse = [], []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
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
