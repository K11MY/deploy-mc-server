import collections, hashlib, io, json, os, pty, select, shutil, struct, subprocess, sys, time, zipfile, zlib
import pytest
from conftest import ROOT, make_chunk, terrain, write_region
from mcserver import dailygames, modlib, playerstats, theme, worldmap


# ---- Maps ----
def test_map_reads_the_right_blocks(server):
    world = worldmap.World(str(server / 'world'))
    assert len(world.where) == 24 * 24
    for wrapped in (2, 3):   # both ways the game stores block names
        top = worldmap.surface(world.chunk(wrapped, 5))
        assert top == [(terrain(wrapped * 16 + i % 16, 80 + i // 16), 70) for i in range(256)]
    assert world.chunk(99, 99) is None


def test_map_skips_unfinished_and_damaged_chunks(tmp_path):
    region = tmp_path / 'dimensions/minecraft/overworld/region'
    write_region(region, [make_chunk(0, 0, terrain) | {'Status': 'minecraft:noise'}, make_chunk(1, 0, terrain)])
    raw = bytearray((region / 'r.0.0.mca').read_bytes())
    world = worldmap.World(str(tmp_path))
    assert world.chunk(0, 0) is None and world.chunk(1, 0)
    raw[world.where[1, 0][1] + 5:] = b'\xff' * 50
    (region / 'r.0.0.mca').write_bytes(raw)
    assert world.chunk(1, 0) is None


def test_png_is_valid():
    data = worldmap.png([[(255, 0, 0), (0, 255, 0)]], 3)
    assert data[:8] == b'\x89PNG\r\n\x1a\n' and struct.unpack('>II', data[16:24]) == (6, 3)
    at = data.index(b'IDAT')
    assert zlib.decompress(data[at + 4:at + 4 + struct.unpack('>I', data[at - 4:at])[0]]) == (b'\0' + b'\xff\0\0' * 3 + b'\0\xff\0' * 3) * 3


def test_known_colours():
    c = worldmap.colour
    assert c('minecraft:water') == worldmap.WATER and c('minecraft:spruce_leaves') != c('minecraft:oak_leaves')
    assert c('minecraft:snow') != c('minecraft:sand') and c('some:unknown_thing') == worldmap.OTHER


# ---- Daily puzzles and statistics ----
def test_puzzles_are_made_once_a_day(server, tmp_path):
    dailygames.make(str(server), str(tmp_path), 'Australia/Sydney')
    first = (tmp_path / 'games.json').read_text()
    dailygames.make(str(server), str(tmp_path), 'Australia/Sydney')
    assert (tmp_path / 'games.json').read_text() == first
    g = json.loads(first)
    assert g['number'] == 1 and (tmp_path / g['where']['image']).exists() and g['where']['spawn'] == [8, -16]
    assert 64 <= g['where']['x'] <= 24 * 16 - 64
    assert g['who']['players'] == ['Alex', 'Bo_b', 'Cy']   # the visitor has not played for long enough
    assert len(g['who']['clues']) == 5 and all(g['who']['clues']) and g['who']['answer'] not in ''.join(g['who']['clues'])
    for n in range(2, 5):
        (tmp_path / 'games.json').write_text(json.dumps(json.loads((tmp_path / 'games.json').read_text()) | {'day': '2020-01-01'}))
        dailygames.make(str(server), str(tmp_path), 'UTC')
        assert json.loads((tmp_path / 'games.json').read_text())['number'] == n
    assert sorted(p.name for p in tmp_path.glob('*.png')) == ['where-3.png', 'where-4.png']


def test_tomorrow_is_ready_before_midnight(server, tmp_path):
    import datetime
    from zoneinfo import ZoneInfo
    # 5 April 2026 is when Sydney's clocks go back
    at = lambda *a: datetime.datetime(2026, 4, *a, tzinfo=ZoneInfo('Australia/Sydney'))
    go = lambda *a: dailygames.make(str(server), str(tmp_path), '', now=at(*a))
    load = lambda name: json.loads((tmp_path / name).read_text())
    go(4, 23, 49)
    today = load('games.json')
    assert today['day'] == '2026-04-04' and not (tmp_path / 'next.json').exists()
    go(4, 23, 50)
    ready = load('next.json')
    go(4, 23, 59)
    assert load('next.json') == ready and load('games.json') == today
    assert (ready['day'], ready['number'], len(ready['used'])) == ('2026-04-05', 2, 2)
    assert (tmp_path / 'where-2.png').exists()
    go(5, 0, 0)
    assert load('games.json') == ready and not (tmp_path / 'next.json').exists()
    go(9, 12, 0)   # the machine was off for days
    assert (load('games.json')['day'], load('games.json')['number']) == ('2026-04-09', 3)


def test_a_new_game_joins_todays_puzzles(server, tmp_path):
    dailygames.make(str(server), str(tmp_path), 'UTC')
    g = json.loads((tmp_path / 'games.json').read_text())
    questions = g.pop('more')
    assert len(questions) == 5
    (tmp_path / 'games.json').write_text(json.dumps(g))
    dailygames.make(str(server), str(tmp_path), 'UTC')
    after = json.loads((tmp_path / 'games.json').read_text())
    assert after.pop('more') and after == g


def test_questions_are_fair(tmp_path):
    (tmp_path / 'world/players/stats').mkdir(parents=True)
    (tmp_path / 'usercache.json').write_text(json.dumps([{'uuid': str(i), 'name': f'P{i}'} for i in range(4)]))
    for i in range(4):
        things = {f'minecraft:thing_{n}': 10 + (i * n) % 37 for n in range(40)}
        (tmp_path / f'world/players/stats/{i}.json').write_text(json.dumps({'stats': {'minecraft:custom': {'minecraft:play_time': 72000, 'minecraft:jump': i, 'minecraft:open_chest': 9 * i}, 'minecraft:mined': things, 'minecraft:used': things}}))
    gaps = [0.0] * 5
    for _ in range(40):
        rounds = dailygames.who_did_more(str(tmp_path))
        assert len({q['question'] for q in rounds}) == 5
        for n, q in enumerate(rounds):
            first, second = sorted(q['values'].values(), reverse=True)[:2]
            assert first > second and len(q['values']) in (2, 3) and 'jump' not in q['question']
            gaps[n] += second / first / 40
    assert gaps == sorted(gaps)   # later rounds are closer


def test_one_broken_game_does_not_stop_the_other(server, tmp_path, monkeypatch):
    monkeypatch.setattr(dailygames, 'where_is_this', lambda *a: 1 / 0)
    dailygames.make(str(server), str(tmp_path), 'UTC')
    g = json.loads((tmp_path / 'games.json').read_text())
    assert g['where'] is None and g['who'] and g['more']


def test_clues_never_mention_the_name():
    items = {f'minecraft:item_{i}': i for i in range(5)}
    for _ in range(50):
        c = dailygames.clues({'minecraft:custom': {'minecraft:jump': 1}, 'minecraft:mined': items, 'minecraft:used': items})
        assert len(c) == 5 and '**Item 4**, **Item 3**, **Item 2**' in c[4]
        assert 'name' not in ' '.join(c).lower()


def test_clues_handle_new_players():
    assert len(dailygames.clues({'minecraft:custom': {'minecraft:sleep_in_bed': 1}})) == 5
    assert any('**once**' in c for c in dailygames.clues({'minecraft:custom': {'minecraft:sleep_in_bed': 1}}))


def test_statistics(server, tmp_path):
    p = playerstats.people(str(server), str(tmp_path / 'titles'), {})
    assert set(p) == {'Alex', 'Bo_b', 'Cy', 'Visitor'}
    a = p['Alex']
    assert (a['played'], a['deaths'], a['walked'], a['mined'], a['achieved']) == (3600, 7, 1500, 14, 2)
    assert [(x['title'], x['time']) for x in a['achievements']] == [('Brass Casing', 1798549200), ('Stone Age', 1798546702)]


def test_statistics_keep_old_numbers_while_a_file_is_written(server, tmp_path):
    copy = tmp_path / 's'
    shutil.copytree(server, copy)
    (copy / 'world/players/stats/u1.json').write_text('{"stats": {')
    assert playerstats.people(str(copy), str(tmp_path / 'titles'), {'Alex': 'before'})['Alex'] == 'before'


# ---- Mod updates ----
@pytest.mark.parametrize(('spec', 'ok'), [('[26.4,26.5)', True), ('[26.4]', False), ('[26.4.1]', True), ('(,26.4)', False), ('[26.4.2,)', False), ('', True), (None, True), ('26.4', True), ('[1,2),[26,27)', True)])
def test_version_ranges(spec, ok):
    assert modlib.accepts(spec, '26.4.1') is ok


def jar(spec):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        z.writestr('META-INF/neoforge.mods.toml', f'[[dependencies.x]]\nmodId = "minecraft"\nversionRange = "{spec}"\n')
    return out.getvalue()


@pytest.fixture
def pinned(tmp_path, monkeypatch):
    """A repository with one pinned mod, and a pretend Modrinth and NeoForge."""
    old, new = jar('[26.4,27)'), jar('[26.4.1,27)')
    sha = lambda b: hashlib.sha512(b).hexdigest()
    (tmp_path / 'vars').mkdir()
    (tmp_path / 'vars/main.yml').write_text('minecraft_version: "26.4.1"\nneoforge_version: "26.4.1.7-beta"\nneoforge_installer_sha256: "x"\n')
    (tmp_path / 'vars/mods.yml').write_text(f'mods:\n  - name: jade\n    side: server\n    version: "1"\n    file: "jade-1.jar"\n    url: "u"\n    size: 1\n    sha1: a\n    sha512: {sha(old)}\n')
    for k, v in {'ROOT': '', 'MAIN': 'vars/main.yml', 'MODS': 'vars/mods.yml', 'PREVIOUS': 'vars/previous'}.items():
        monkeypatch.setattr(modlib, k, str(tmp_path / v))
    listing = [{'id': str(i), 'version_number': v, 'version_type': t, 'date_published': d, 'dependencies': [], 'files': [{'primary': True, 'filename': f'jade-{v}.jar', 'url': 'https://x/' + v, 'hashes': {'sha512': sha(b)}}]}
               for i, (v, t, d, b) in enumerate([('1', 'release', '2026-01', old), ('2', 'release', '2026-02', new), ('3', 'beta', '2026-03', new)])]
    web = {'new': new}

    def fetch(url):
        if 'api.modrinth.com' in url:
            return json.dumps(listing).encode()
        if 'api/maven' in url:
            return json.dumps({'versions': ['26.4.1.7-beta', '26.4.1.10-beta', '26.4.0.99', '26.4.1.9']}).encode()
        return b'f' * 64 if url.endswith('.sha256') else web['new']
    monkeypatch.setattr(modlib, 'fetch', fetch)
    monkeypatch.setattr(modlib, 'fetch_json', lambda u: json.loads(fetch(u)))
    return tmp_path, web


def command(monkeypatch, module, *args):
    monkeypatch.setattr(sys, 'argv', ['x', *args])
    try:
        module.cli()
    except SystemExit as e:
        return e.code or 0
    return 0


def test_update_and_undo(pinned, monkeypatch, capsys):
    from mcserver import apply_updates, check_updates
    folder, _ = pinned
    before = (folder / 'vars/mods.yml').read_text()
    assert command(monkeypatch, check_updates) == 0
    out = capsys.readouterr().out
    assert '1 -> 2 [release' in out and '26.4.1.7-beta -> 26.4.1.10-beta' in out   # a beta is not offered for a release
    assert command(monkeypatch, check_updates, '--json', str(folder / 'updates.json')) == 0
    news = json.loads((folder / 'updates.json').read_text())
    assert [(u['name'], u['old'], u['new']) for u in news['mods']] == [('jade', '1', '2')] and news['neoforge']['new'] == '26.4.1.10-beta' and not news['unchecked']
    assert command(monkeypatch, apply_updates, 'jade', '--neoforge') == 0
    assert 'version: "2"' in (folder / 'vars/mods.yml').read_text() and '26.4.1.10-beta' in (folder / 'vars/main.yml').read_text()
    assert command(monkeypatch, apply_updates, '--undo') == 0
    assert (folder / 'vars/mods.yml').read_text() == before
    assert command(monkeypatch, apply_updates, '--undo') == 'Nothing to undo'


@pytest.fixture
def requested(pinned, monkeypatch):
    """An installed server and a real git repository with a pretend GitHub. Only the other programs that bot-update starts are pretended."""
    from mcserver import bot_update
    top, _ = pinned
    repo, folder = top / 'repo', top / 'base'
    for d in ('bot/state', 'bot/status', 'server/mods', 'client-pack', 'server/libraries/net/neoforged/neoforge/26.4.1.7-beta'):
        (folder / d).mkdir(parents=True)
    repo.mkdir()
    (top / 'vars').rename(repo / 'vars')
    with open(repo / 'vars/main.yml', 'a') as f:
        f.write('service_name: mc\npack_version: 7\n')
    with open(repo / 'vars/mods.yml', 'a') as f:
        f.write('  - name: create\n    side: both\n    version: "1"\n    file: "create-1.jar"\n  - name: iris\n    side: client\n    version: "1"\n    file: "iris-1.jar"\n')
    (repo / '.gitignore').write_text('vars/previous/\n')
    for k, v in {'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}.items():
        monkeypatch.setenv(k, v)

    def git(*args, cwd=repo):
        return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()
    git('init', '-q', '--bare', '-b', 'main', str(top / 'github.git'), cwd=top)
    git('init', '-q', '-b', 'main')
    git('add', '-A')
    git('commit', '-qm', 'start')
    git('remote', 'add', 'origin', str(top / 'github.git'))
    git('push', '-q', 'origin', 'main')

    def point(root):
        for k, v in {'ROOT': '', 'MAIN': 'vars/main.yml', 'MODS': 'vars/mods.yml', 'PREVIOUS': 'vars/previous'}.items():
            monkeypatch.setattr(modlib, k, os.path.join(root, v))
    point(str(repo))
    for name in ('jade-1.jar', 'create-1.jar'):
        (folder / 'server/mods' / name).touch()
    (folder / 'client-pack/neoforge-26.4.1-curseforge.zip').write_bytes(b'the pack')
    (folder / 'bot/status/updates.json').write_text(json.dumps({'time': 1, 'mods': [{'name': 'jade'}, {'name': 'create'}], 'neoforge': {'old': '7', 'new': '10'}}))
    did = {'calls': [], 'upgrade': 'works', 'backup': 'inactive', 'git': git, 'repo': repo, 'github': lambda *a: git('--git-dir', str(top / 'github.git'), *a)}
    real = bot_update.run

    def run(*cmd, log=None, cwd=None, env=None):
        name = os.path.basename(cmd[0])
        did['calls'].append([name, *cmd[1:]])
        if name == 'git':
            return (0, 'git@github.com:some/repo.git\n') if cmd[1:3] == ('remote', 'get-url') else real(*cmd, log=log, cwd=cwd, env=env)
        if name == 'apply-updates':
            from mcserver import apply_updates
            point(env['MCSERVER_ROOT'])
            import contextlib
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = command(monkeypatch, apply_updates, *cmd[1:])
            point(str(repo))
            return code, out.getvalue()
        if name == 'systemctl':
            return 0, 'active' if cmd[1] == 'is-active' else did['backup']
        if name == 'ansible-playbook':
            if did['upgrade'] != 'rolls back':
                for x in modlib.load()[1]:
                    (folder / 'server/mods' / x['file']).touch()
                (folder / 'server/libraries/net/neoforged/neoforge' / modlib.load()[0]['neoforge_version']).mkdir(exist_ok=True)
            elif log:
                with open(log, 'a') as f:
                    f.write('The upgrade failed and the old mods, world and settings were restored')
        return int(did['upgrade'] != 'works'), ''
    monkeypatch.setattr(bot_update, 'run', run)

    def go(request):
        (folder / 'bot/state/update').write_text(request if isinstance(request, str) else json.dumps(request))
        result = folder / 'bot/status/update-result.json'
        result.unlink(missing_ok=True)
        assert command(monkeypatch, bot_update, str(folder / 'bot')) == 0
        assert not os.path.lexists(folder / 'bot/state/update')
        return json.loads(result.read_text()) if result.exists() else None

    def github(**run):
        """What GitHub says about the test, or an error if nothing is given."""
        asked = []

        def fetch_json(url):
            asked.append(url)
            if not run:
                raise OSError('no answer')
            return {'workflow_runs': [run]}
        with monkeypatch.context() as c:
            c.setattr(modlib, 'fetch_json', fetch_json)
            assert command(c, bot_update, '--watch', str(folder / 'bot')) == 0
        did['asked'] = asked
        return last_test(folder)
    did['says'] = github
    return folder, did, go


def last_test(folder):
    return json.loads((folder / 'bot/status/update-test.json').read_text())


PASSED = {'status': 'completed', 'conclusion': 'success', 'html_url': 'https://x/1'}
INSTALL = {'do': 'install'}


def pick(*names):
    return {'do': 'test', 'mods': list(names)}


def test_updates_are_tested_on_github_and_then_installed(requested):
    folder, did, go = requested
    git, before = did['git'], did['git']('rev-parse', 'HEAD')
    assert go(pick('jade', 'neoforge')) is None
    t = last_test(folder)
    assert t['state'] == 'testing' and [(c['name'], c['old'], c['new']) for c in t['mods']] == [('jade', '1', '2'), ('NeoForge', '26.4.1.7-beta', '26.4.1.10-beta')]
    assert did['github']('rev-parse', 'mod-updates') == t['commit'] and did['github']('rev-parse', 'main') == before
    assert did['github']('diff', '--name-only', 'main', 'mod-updates').split() == ['vars/main.yml', 'vars/mods.yml']
    # Until GitHub is done, nothing here has changed and nothing can be installed
    assert git('rev-parse', 'HEAD') == before and not git('status', '--porcelain') and not (folder / 'bot/update-work').exists()
    assert did['says']()['state'] == 'testing' and did['says'](status='in_progress')['state'] == 'testing'
    assert t['commit'] in did['asked'][0] and 'repos/some/repo/' in did['asked'][0]
    assert 'no update that GitHub has tested' in go(INSTALL)['text'] and not any(c[0] == 'ansible-playbook' for c in did['calls'])
    assert did['says'](**PASSED)['state'] == 'passed'
    r = go(INSTALL)
    assert r['state'] == 'ok' and '- jade: 1 → 2' in r['text'] and 'pack version 8' in r['text'] and r['pack'] == 'player-pack-8-curseforge.zip'
    assert (folder / 'bot/status/player-pack.zip').read_bytes() == b'the pack'
    assert git('rev-parse', 'HEAD') == t['commit'] == did['github']('rev-parse', 'main') and 'mod-updates' not in did['github']('branch')
    assert modlib.load()[0]['pack_version'] == 8 and not (folder / 'bot/status/update-test.json').exists()
    assert go(INSTALL)['state'] == 'refused'   # once is enough


def test_server_only_updates_need_no_new_pack(requested):
    folder, did, go = requested
    go(pick('jade'))
    assert last_test(folder)['pack'] is None
    did['says'](**PASSED)
    r = go(INSTALL)
    assert r['state'] == 'ok' and 'pack' not in r and 'ack version' not in r['text'] and modlib.load()[0]['pack_version'] == 7


@pytest.mark.parametrize(('upgrade', 'state', 'version'), [('late step fails', 'partly', '2'), ('rolls back', 'failed', '1')])
def test_an_install_that_goes_wrong(requested, upgrade, state, version):
    _, did, go = requested
    before = did['git']('rev-parse', 'HEAD')
    go(pick('jade', 'neoforge'))
    did['says'](**PASSED)
    did['upgrade'] = upgrade
    r = go(INSTALL)
    assert r['state'] == state and modlib.load()[1][0]['version'] == version   # vars/ always matches what is installed
    back = upgrade == 'rolls back'
    assert ('put back' in r['text']) == back and (did['git']('rev-parse', 'HEAD') == before) == back == (did['github']('rev-parse', 'main') == before)


@pytest.mark.parametrize(('answer', 'later'), [({'status': 'completed', 'conclusion': 'failure', 'html_url': 'https://x/1'}, 0), ({'status': 'completed', 'conclusion': 'cancelled', 'html_url': 'https://x/1'}, 0), ({}, 99999)])
def test_what_github_did_not_pass_is_never_installed(requested, answer, later):
    folder, did, go = requested
    go(pick('jade'))
    path = folder / 'bot/status/update-test.json'
    path.write_text(json.dumps(last_test(folder) | {'since': time.time() - later}))
    assert did['says'](**answer)['state'] == 'failed'
    assert go(INSTALL)['state'] == 'refused' and not any(c[0] == 'ansible-playbook' for c in did['calls'])


@pytest.mark.parametrize('request_text', [pick('iris'), pick('unknown'), pick('jade', 'unknown'), pick('--all'), pick('--undo'), pick(), pick(1), {'do': 'install', 'commit': 'x'}, {'do': 'x'}, ['jade'], 'x', ''])
def test_requests_that_are_not_allowed_change_nothing(requested, request_text):
    folder, did, go = requested
    assert go(request_text)['state'] == 'refused'
    assert not did['git']('status', '--porcelain') and did['github']('branch').split() == ['*', 'main']
    assert not any(c[0] in ('apply-updates', 'ansible-playbook') for c in did['calls']) and not (folder / 'bot/status/update-test.json').exists()


def test_updates_wait_for_backups_and_unfinished_changes(requested, monkeypatch):
    from mcserver import bot_update
    folder, did, go = requested
    go(pick('jade'))
    did['says'](**PASSED)
    did['backup'] = 'activating'
    assert 'backup is running' in go(INSTALL)['text']
    did['backup'] = 'inactive'
    with open(did['repo'] / 'vars/main.yml', 'a') as f:
        f.write('# being edited\n')
    assert 'unfinished work' in go(INSTALL)['text'] and 'unfinished work' in go(pick('jade'))['text']
    did['git']('commit', '-qam', 'another change')
    assert 'unfinished work' in go(INSTALL)['text']   # not on GitHub yet
    did['git']('push', '-q', 'origin', 'main')
    assert 'has changed since' in go(INSTALL)['text']
    (folder / 'server/mods/create-1.jar').unlink()   # as if a new Create was pinned but not installed yet
    assert 'waiting to be installed' in go(pick('jade'))['text']
    (folder / 'secret').write_text(json.dumps(INSTALL))
    (folder / 'bot/state/update').symlink_to(folder / 'secret')
    assert command(monkeypatch, bot_update, str(folder / 'bot')) == 0
    assert 'could not be read' in json.loads((folder / 'bot/status/update-result.json').read_text())['text'] and (folder / 'secret').exists()


@pytest.mark.parametrize(('bad', 'why'), [(b'tampered', 'checksum'), (None, 'only accepts')])
def test_bad_downloads_are_refused(pinned, monkeypatch, capsys, bad, why):
    from mcserver import apply_updates
    folder, web = pinned
    before = (folder / 'vars/mods.yml').read_text()
    if bad:
        web['new'] = bad
    else:
        monkeypatch.setattr(modlib, 'wrong_minecraft', lambda *a: '[26.4]')
    assert command(monkeypatch, apply_updates, '--all') == 1
    assert why in capsys.readouterr().out and (folder / 'vars/mods.yml').read_text() == before


def test_wrong_minecraft():
    assert modlib.wrong_minecraft(jar('[26.4]'), '26.4.1') == '[26.4]' and modlib.wrong_minecraft(jar('[26.4,)'), '26.4.1') is None


# ---- The repository's own settings ----
def test_pinned_mods_are_complete():
    main, mods = modlib.load()
    assert len({m['name'] for m in mods}) == len(mods) and main['accept_eula'] in (True, False)
    for m in mods:
        assert m['side'] in ('both', 'client', 'server') and len(m['sha512']) == 128 and len(m['sha1']) == 40 and m['url'].startswith('https://'), m['name']
        assert m['side'] == 'server' or m['curseforge_file'], m['name']


@pytest.mark.parametrize(('zone', 'code', 'saved'), [('AEDT', 0, 'Australia/Sydney'), ('aest', 0, 'Australia/Brisbane'), ('australia/perth', 0, 'Australia/Perth'), ('UTC', 3, 'UTC'), ('', 3, 'UTC'), ('Mars', 1, 'UTC'), ('$(id)', 1, 'UTC')])
def test_timezone(tmp_path, zone, code, saved):
    (tmp_path / 'vars').mkdir()
    (tmp_path / 'vars/main.yml').write_text('a: 1\nbot_timezone: UTC   # note\nb: 2\n')
    r = subprocess.run([sys.executable, '-m', 'mcserver.timezone', *([zone] if zone else [])], env=os.environ | {'MCSERVER_ROOT': str(tmp_path)}, capture_output=True, text=True, check=False)
    assert r.returncode == code, r.stderr
    assert (tmp_path / 'vars/main.yml').read_text() == f'a: 1\nbot_timezone: {saved}   # note\nb: 2\n'


def test_themes_use_twelve_different_colours():
    for t in theme.THEMES:
        assert len(set(theme.nearest(t).values())) == 12


# ---- Status and dashboard, with a pretend systemd ----
@pytest.fixture
def machine(tmp_path, server):
    """Settings that point at the test server, and stand-ins for systemctl and journalctl."""
    (tmp_path / 'vars').mkdir()
    main = (ROOT / 'vars/main.yml').read_text().replace('base_dir: /home/Minecraft/neoforge-26.4.1', f'base_dir: {tmp_path}').replace('server-port: 25565', 'server-port: 1')
    (tmp_path / 'vars/main.yml').write_text(main)
    shutil.copy(ROOT / 'vars/mods.yml', tmp_path / 'vars')
    shutil.copytree(server, tmp_path / 'server')
    (tmp_path / 'backups').mkdir()
    (tmp_path / 'backups/minecraft-1.tar.gz').write_bytes(b'x')
    tools = tmp_path / 'bin'
    tools.mkdir()
    (tools / 'systemctl').write_text(f'''#!/bin/sh
case "$1" in show) ;; *) echo "$*" >> {tmp_path}/calls; exit 0;; esac
state=active; [ -e {tmp_path}/stopped ] && case "$2" in *1.service) state=inactive;; esac
printf 'ActiveState=%s\\nSubState=x\\nNRestarts=0\\nMemoryCurrent=1073741824\\nCPUUsageNSec=1\\nInvocationID=abc\\nActiveEnterTimestampMonotonic=1\\nResult=success\\n' "$state"
''')
    (tools / 'journalctl').write_text('''#!/bin/sh
case "$*" in
*-f*) echo "Dec 29 12:00:00 host java[1]: [12:00:00] [Server thread/INFO] [minecraft/MinecraftServer]: Alex joined the game"
      echo "Dec 29 12:00:01 host java[1]: [12:00:01] [Server thread/ERROR] [minecraft/X]: Something broke"; sleep 60;;
*watchdog*) ;;
*) echo "[12:00:01] [Server thread/ERROR] [minecraft/X]: Something broke"; echo "Can't keep up";;
esac
''')
    for t in tools.iterdir():
        t.chmod(0o755)
    return tmp_path, os.environ | {'MCSERVER_ROOT': str(tmp_path), 'PATH': f'{tools}:{os.environ["PATH"]}', 'TERM': 'xterm-256color', 'LC_ALL': 'C.UTF-8'}


def test_status_text_and_json(machine):
    folder, env = machine
    r = subprocess.run([sys.executable, '-m', 'mcserver.status', '--errors'], env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 1 and 'Needs attention' in r.stdout and '1x ERROR' in r.stdout and '\033' not in r.stdout, r.stderr
    (folder / 'out').mkdir()
    r = subprocess.run([sys.executable, '-m', 'mcserver.status', '--json', str(folder / 'out/status.json')], env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0 and not r.stderr, r.stderr
    s = json.loads((folder / 'out/status.json').read_text())
    assert s['state'] == 'active' and s['answers'] is False and s['lag'] == 1 and s['voice'] is None and s['free_memory_gb'] > 0 and 'Alex' in s['people'] and (folder / 'out/games.json').exists()
    (folder / 'stopped').touch()
    subprocess.run([sys.executable, '-m', 'mcserver.status', '--json', str(folder / 'out/status.json')], env=env, check=True)
    assert json.loads((folder / 'out/status.json').read_text())['state'] == 'inactive'


last_output = collections.deque(maxlen=20)


def read_screen(fd):
    """If the dashboard has stopped, show what it printed last: that has the reason."""
    try:
        last_output.append(os.read(fd, 65536))
    except OSError:
        pytest.fail('The dashboard stopped: ' + b''.join(last_output)[-2500:].decode(errors='replace'))
    return last_output[-1]


@pytest.mark.parametrize('size', [(24, 80), (40, 150)])
def test_dashboard(machine, size):
    import fcntl, pyte, termios
    folder, env = machine
    pid, fd = pty.fork()
    if pid == 0:
        time.sleep(0.3)
        os.execve(sys.executable, [sys.executable, '-m', 'mcserver.dashboard'], env)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', *size, 0, 0))
    screen = pyte.Screen(size[1], size[0])
    stream = pyte.ByteStream(screen)

    def until(words):
        end = time.time() + 15
        while words not in '\n'.join(screen.display):
            assert time.time() < end, '\n'.join(screen.display)
            if select.select([fd], [], [], 0.1)[0]:
                stream.feed(read_screen(fd))
    until('joined the game')
    until('Something broke')
    for key, words in (('f', 'log: problems'), ('t', 'Frappe'), ('q', '')):
        os.write(fd, key.encode())
        until(words)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
    assert not (folder / 'calls').exists()   # nothing was started or stopped


def test_dashboard_asks_before_acting(machine):
    if os.geteuid():
        pytest.skip('the control keys need root')
    import fcntl, termios
    folder, env = machine
    pid, fd = pty.fork()
    if pid == 0:
        time.sleep(0.3)
        os.execve(sys.executable, [sys.executable, '-m', 'mcserver.dashboard'], env)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 100, 0, 0))

    def press(keys, wait=1.0):
        os.write(fd, keys)
        end = time.time() + wait
        while time.time() < end:
            if select.select([fd], [], [], 0.1)[0]:
                read_screen(fd)
    press(b'', 2)
    press(b'r')
    press(b'n')
    assert not (folder / 'calls').exists()
    press(b'r')
    press(b'y')
    assert (folder / 'calls').read_text() == 'restart minecraft-26-4-1.service\n'
    os.write(fd, b'q')
    os.waitpid(pid, 0)


# ---- Server console ----
LINE = '[30Dec2026 09:51:37.624] [Server thread/{}] [net.minecraft.server.MinecraftServer/]: {}\n'


@pytest.fixture
def console(tmp_path, monkeypatch):
    """A stand-in server that answers on its log, reading the pipe the way the real one does."""
    import threading
    from mcserver import console as c
    monkeypatch.setattr(c, 'FIFO', str(tmp_path / 'console'))
    monkeypatch.setattr(c, 'LOG', str(tmp_path / 'latest.log'))
    (tmp_path / 'latest.log').write_text(LINE.format('INFO', 'old line'))
    os.mkfifo(c.FIFO)
    pipe = open(os.open(c.FIFO, os.O_RDWR), closefd=True)
    c.got = []

    def serve():
        for line in pipe:
            c.got.append(line.rstrip('\n'))
            if line == 'end\n':
                return
            with open(c.LOG, 'a') as f:
                f.write(LINE.format('INFO', f'ran {line.strip()}'))
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    yield c
    with open(c.FIFO, 'w') as f:
        f.write('end\n')
    t.join(5)
    pipe.close()


def test_console_runs_a_command_and_shows_only_the_reply(console, capsys, monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['server-console', '/whitelist', 'add', "it's", '@a[x=1]'])
    console.cli()
    assert console.got == ["whitelist add it's @a[x=1]"]
    assert capsys.readouterr().out == "09:51:37 ran whitelist add it's @a[x=1]\n"


def test_console_asks_before_turning_the_server_off(console, capsys, monkeypatch):
    for words in (['stop'], ['/stop'], ['minecraft:stop']):
        monkeypatch.setattr(sys, 'argv', ['server-console', *words])
        monkeypatch.setattr(sys, 'stdin', io.StringIO('yes\n'))   # not a person at a terminal
        with pytest.raises(SystemExit, match='Not stopped'):
            console.cli()
    assert console.got == [] and not console.stops('stopsound @a')


def test_console_refuses_more_than_one_line(console):
    with pytest.raises(SystemExit, match='one line'):
        console.send('list\nop Alex')
    assert console.got == []


def test_console_when_the_server_is_off(tmp_path, monkeypatch):
    from mcserver import console as c
    monkeypatch.setattr(c, 'FIFO', str(tmp_path / 'console'))
    with pytest.raises(SystemExit, match='not running'):
        c.send('list')
    os.mkfifo(c.FIFO)   # left behind, with nobody reading it
    with pytest.raises(SystemExit, match='not running'):
        c.send('list')


def test_console_follows_a_new_log_file(console):
    log = console.Log()
    with open(console.LOG, 'a') as f:
        f.write(LINE.format('WARN', 'last\x1b[2J') + 'half')
    assert log.lines() == ['09:51:37 WARN last[2J']
    os.rename(console.LOG, console.LOG + '.old')
    log.part = ''
    with open(console.LOG, 'w') as f:
        f.write(LINE.format('INFO', 'first'))
    assert log.lines() == ['09:51:37 first']


@pytest.mark.parametrize(('online', 'minutes', 'said'), [
    ([2] * 999, 5, ['5 minutes', '2 minutes', '1 minute ', '10 seconds']), ([1] * 999, 1, ['1 minute ', '10 seconds']), ([0], 5, []), ([2, 2, 0], 5, ['5 minutes'])])
def test_players_get_a_countdown(monkeypatch, online, minutes, said):
    from mcserver import console as c
    clock, sent, people = [0.0], [], iter(online)
    monkeypatch.setattr(c, 'time', type('t', (), {'monotonic': lambda: clock[0], 'sleep': lambda s: clock.__setitem__(0, clock[0] + max(s, 0.01))}))
    monkeypatch.setattr(c.s, 'ping', lambda: {'players': {'online': next(people, 0)}})
    monkeypatch.setattr(c, 'send', sent.append)
    c.warn(minutes, 'daily backup')
    assert len(sent) == len(said) and all(a in b and '(daily backup)' in b for a, b in zip(said, sent, strict=True))
    if len(said) > 1:
        assert abs(clock[0] - minutes * 60) < 1


def test_a_server_that_is_off_needs_no_countdown(monkeypatch):
    from mcserver import console as c

    def ping():
        raise ConnectionRefusedError
    monkeypatch.setattr(c.s, 'ping', ping)
    monkeypatch.setattr(sys, 'argv', ['server-warn', 'restart'])
    c.warn_cli()
