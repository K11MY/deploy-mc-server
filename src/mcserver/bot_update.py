"""Tests and installs the mod updates that the bot's owner chose on Discord. Systemd units start it.

  bot-update BOT_FOLDER            act on a request from the bot
  bot-update --watch BOT_FOLDER    see whether GitHub has finished testing

Testing: the chosen versions are pinned in a commit of their own, on top of main, and pushed to the branch mod-updates. GitHub then installs
them on a clean machine. Installing: that same commit, and only if GitHub passed it, is installed here and then pushed to main.

Requests come from the bot's container, so nothing in them is trusted: they can only name mods that have a known update, or ask for what was
tested. Versions, addresses and checksums come from Modrinth, CurseForge and vars/, as with "just update". The bot sends the results.
"""
import json, os, re, shutil, subprocess, sys, time
from . import modlib as m

BRANCH = 'mod-updates'
PATIENCE = 90 * 60   # GitHub normally needs about 12 minutes


class Refused(Exception):
    """Nothing was changed; the text says why."""


def write(path, data):
    with open(path + '.new', 'w') as f:
        json.dump(data, f)
    os.chmod(path + '.new', 0o644)
    os.replace(path + '.new', path)


def read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def take(path):
    """Read the request and remove it. The bot owns that folder, so a link or a pipe there must not be followed."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as f:
            data = f.read(5000)
    except OSError:
        data = b''
    os.unlink(path)
    try:
        r = json.loads(data)
    except ValueError:
        r = None
    if r == {'do': 'install'}:
        return None
    names = r.get('mods') if isinstance(r, dict) and r.get('do') == 'test' else None
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        raise Refused('The request could not be read.')
    return sorted(set(names))


def run(*cmd, log=None, cwd=None, env=None):
    r = subprocess.run(cmd, cwd=cwd or m.ROOT, env=os.environ | (env or {}), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    if log:
        with open(log, 'a') as f:
            f.write(f'$ {" ".join(cmd)}\n{r.stdout}\n')
    return r.returncode, r.stdout


def tool(name):
    return os.path.join(os.path.dirname(sys.executable), name)


class Job:
    def __init__(self, folder):
        self.status, self.work = os.path.join(folder, 'status'), os.path.join(folder, 'update-work')
        self.log = os.path.join(folder, 'last-update.log')
        self.tested, self.result = (os.path.join(self.status, f) for f in ('update-test.json', 'update-result.json'))
        self.wish = os.path.join(folder, 'state', 'update')
        self.base = os.path.dirname(folder)
        self.main, self.mods = m.load()

    def git(self, *args, cwd=None):
        code, out = run('git', *args, log=self.log, cwd=cwd, env={'GIT_SSH_COMMAND': 'ssh -o BatchMode=yes -o ConnectTimeout=20', 'GIT_TERMINAL_PROMPT': '0'})
        if code:
            raise Refused(f'`git {args[0]}` did not work. The reason is in `bot/last-update.log` on the server.')
        return out.strip()

    def start_log(self):
        with open(os.open(self.log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f:
            f.write(time.strftime('%F %T\n'))

    def ready(self):
        """Only build on what is installed and on GitHub. Otherwise this would also install what someone is still preparing."""
        installed = os.path.join(self.base, 'server', 'mods')
        if any(x['side'] != 'client' and not os.path.exists(os.path.join(installed, x['file'])) for x in self.mods) \
                or not os.path.isdir(os.path.join(self.base, 'server/libraries/net/neoforged/neoforge', self.main['neoforge_version'])):
            raise Refused('Other changes in vars/ are waiting to be installed. Run `just upgrade` on the server first.')
        self.git('fetch', '--quiet', 'origin', 'main')
        head = self.git('rev-parse', 'HEAD')
        if self.git('status', '--porcelain', '--untracked-files=no') or self.git('rev-parse', '--abbrev-ref', 'HEAD') != 'main' or head != self.git('rev-parse', 'origin/main'):
            raise Refused('The repository on the server has unfinished work, or differs from `main` on GitHub.')
        return head

    def test(self, names):
        news = read(os.path.join(self.status, 'updates.json'))
        known = {u['name'] for u in news.get('mods', [])} | ({'neoforge'} if news.get('neoforge') else set())
        if set(names) - known:
            raise Refused('It asked for something that has no known update.')
        base = self.ready()
        if os.path.exists(self.tested):
            os.unlink(self.tested)
        run('git', 'worktree', 'remove', '--force', self.work)   # left behind if the machine stopped halfway
        shutil.rmtree(self.work, ignore_errors=True)
        run('git', 'worktree', 'prune')
        self.git('worktree', 'add', '--quiet', '--detach', self.work, base)
        try:
            wanted = [n for n in names if n != 'neoforge'] + ['--neoforge'] * ('neoforge' in names)
            _, out = run(tool('apply-updates'), *wanted, log=self.log, env={'MCSERVER_ROOT': self.work})
            main, mods = m.load(self.work)
            old = {x['name']: x for x in self.mods}
            changed = [{'name': x['name'], 'old': old[x['name']]['version'], 'new': x['version'], 'side': x['side']} for x in mods if x['file'] != old[x['name']]['file']]
            if main['neoforge_version'] != self.main['neoforge_version']:
                changed.append({'name': 'NeoForge', 'old': self.main['neoforge_version'], 'new': main['neoforge_version'], 'side': 'both'})
            skipped = re.findall(r'(?m)^  (.+)$', out.split('Skipped:\n', 1)[1]) if 'Skipped:\n' in out else []
            if not changed:
                raise Refused('\n'.join(['No newer version could be used:', *skipped[:10]]))
            pack = None
            if any(c['side'] != 'server' for c in changed):
                pack = main['pack_version'] + 1
                path = os.path.join(self.work, 'vars/main.yml')
                with open(path) as f:
                    text, n = re.subn(r'(?m)^pack_version: \d+', f'pack_version: {pack}', f.read())
                if n != 1:
                    raise Refused('There is no `pack_version` in vars/main.yml.')
                m.write(path, text)
            title = f'Update {", ".join(c["name"] for c in changed)}' if len(changed) < 4 else f'Update {len(changed)} mods'
            body = '\n'.join(f'- {c["name"]}: {c["old"]} -> {c["new"]}' for c in changed)
            self.git('commit', '--quiet', '--all', '-m', title, '-m', body + '\n\nChosen on Discord.', cwd=self.work)
            commit = self.git('rev-parse', 'HEAD', cwd=self.work)
            self.git('push', '--quiet', '--force', 'origin', f'{commit}:refs/heads/{BRANCH}')
        finally:
            run('git', 'worktree', 'remove', '--force', self.work, log=self.log)
        write(self.tested, {'time': time.time(), 'since': time.time(), 'state': 'testing', 'commit': commit, 'base': base, 'pack': pack, 'mods': changed, 'skipped': skipped[:10]})

    def watch(self):
        t = read(self.tested)
        if t.get('state') != 'testing':
            return
        where = re.search(r'github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$', run('git', 'remote', 'get-url', 'origin')[1].strip())
        try:
            runs = m.fetch_json(f'https://api.github.com/repos/{where[1]}/actions/runs?event=push&head_sha={t["commit"]}')['workflow_runs']
        except (OSError, ValueError, KeyError, TypeError) as e:
            runs = []
            print(f'GitHub could not be asked: {type(e).__name__}')
        r = runs[0] if runs else {}
        if r.get('status') == 'completed':
            t |= {'state': 'passed' if r['conclusion'] == 'success' else 'failed', 'link': r['html_url']}
        elif time.time() - t['since'] > PATIENCE:
            t |= {'state': 'failed', 'link': None}
        else:
            return
        write(self.tested, t | {'time': time.time()})
        print('The test has', t['state'])

    def install(self):
        t = read(self.tested)
        if t.get('state') != 'passed':
            raise Refused('There is no update that GitHub has tested.')
        service = self.main['service_name']
        if run('systemctl', 'show', '-p', 'ActiveState', '--value', service + '-backup.service')[1].strip() == 'activating':
            raise Refused('A backup is running. Try again in a few minutes.')
        if self.ready() != t['base']:
            os.unlink(self.tested)
            raise Refused('`main` has changed since this was tested. Choose the updates again with /update.')
        write(self.result, {'time': time.time(), 'state': 'running', 'text': ''})
        self.git('merge', '--quiet', '--ff-only', t['commit'])
        code, _ = run('ansible-playbook', 'upgrade.yml', log=self.log)
        os.unlink(self.tested)
        lines = [f'- {c["name"]}: {c["old"]} → {c["new"]}' for c in t['mods']]
        new, mods = m.load()
        there = all(os.path.exists(os.path.join(self.base, 'server/mods', x['file'])) for x in mods if x['side'] != 'client') \
            and os.path.isdir(os.path.join(self.base, 'server/libraries/net/neoforged/neoforge', new['neoforge_version']))
        # After a rollback the NeoForge files can still be there, so the playbook's own word counts as well
        if code and (not there or 'The upgrade failed and the old mods' in read_text(self.log)):
            self.git('reset', '--quiet', '--keep', t['base'])
            running = run('systemctl', 'is-active', service + '.service')[1].strip() == 'active'
            return {'state': 'failed', 'text': '\n'.join(lines) + '\nThe old versions were put back' + (' and the server is running.' if running else ', but **the server is not running**.')
                    + ' The reason is in `bot/last-update.log` on the server.'}
        if code:
            lines.append('A later step failed; see `bot/last-update.log` on the server.')
        try:
            self.git('push', '--quiet', 'origin', 'HEAD:main')
            run('git', 'push', '--quiet', 'origin', '--delete', BRANCH, log=self.log)
        except Refused:
            lines.append('GitHub does not have this change yet: run `git push` on the server.')
        run(tool('check-updates'), '--json', os.path.join(self.status, 'updates.json'), log=self.log)
        out = {'state': 'partly' if code else 'ok', 'text': '\n'.join(lines)}
        pack = os.path.join(self.base, 'client-pack', f'neoforge-{new["minecraft_version"]}-curseforge.zip')
        if t['pack'] and not code and os.path.exists(pack):
            name = f'player-pack-{t["pack"]}-curseforge.zip'
            shutil.copyfile(pack, os.path.join(self.status, 'player-pack.zip'))
            os.chmod(os.path.join(self.status, 'player-pack.zip'), 0o644)
            out |= {'pack': name}
            out['text'] += f'\n\n📦 **Players need pack version {t["pack"]} to join.** Here is the CurseForge zip to send them.'
        elif t['pack']:
            out['text'] += f'\n\n📦 **Players need pack version {t["pack"]} to join.** It is in the `client-pack` folder on the server.'
        return out


def read_text(path):
    with open(path) as f:
        return f.read()


def cli():
    folder = os.path.abspath(sys.argv[-1])
    if '--watch' in sys.argv[1:-1]:
        return Job(folder).watch()
    out = None
    try:
        names = take(os.path.join(folder, 'state', 'update'))
        job = Job(folder)
        job.start_log()
        out = job.install() if names is None else job.test(names)
    except Refused as e:
        out = {'state': 'refused', 'text': str(e)}
    except Exception as e:
        out = {'state': 'failed', 'text': f'It stopped unexpectedly ({type(e).__name__}). Check the server.'}
    if out:
        write(os.path.join(folder, 'status', 'update-result.json'), {'time': time.time()} | out)
        print(f'{out["state"]}: {out["text"]}')
    else:
        print('GitHub is testing: ' + ', '.join(names))


if __name__ == '__main__':
    cli()
