"""Shared code for check-updates and apply-updates."""
import io, json, os, re, shutil, time, tomllib, urllib.parse, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor
import yaml

# The repository: this package is always installed in editable mode, or MCSERVER_ROOT says where vars/ is
ROOT = os.environ.get('MCSERVER_ROOT') or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAIN, MODS = (os.path.join(ROOT, 'vars', f) for f in ('main.yml', 'mods.yml'))
PREVIOUS = os.path.join(ROOT, 'vars', 'previous')
MAVEN = 'https://maven.neoforged.net'


def fetch(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'minecraft-mod-updater/1.0'})
    for attempt in range(3):
        try:
            return urllib.request.urlopen(req, timeout=30).read()
        except OSError as e:
            if attempt == 2 or getattr(e, 'code', 500) in (400, 403, 404):
                raise
            time.sleep(2)


def fetch_json(url):
    return json.loads(fetch(url))


def load(root=None):
    with open(os.path.join(root, 'vars/main.yml') if root else MAIN) as a, open(os.path.join(root, 'vars/mods.yml') if root else MODS) as b:
        return yaml.safe_load(a), yaml.safe_load(b)['mods']


def newest_curseforge(mod, mc):
    """The same as newest(), for a mod that is only on CurseForge."""
    kinds = {1: 'release', 2: 'beta', 3: 'alpha'}
    project = mod['curseforge_project']
    files = fetch_json(f'https://www.curseforge.com/api/v1/mods/{project}/files?pageIndex=0&pageSize=50')['data']
    versions = [{'id': f['id'], 'version_number': re.sub(r'\.jar$', '', f['fileName']).split(mc + '-')[-1],
                 'version_type': kinds[f['releaseType']], 'date_published': f['dateCreated'], 'dependencies': [],
                 'files': [{'primary': True, 'filename': f['fileName'], 'hashes': {}, 'curseforge_file': f['id'],
                            'url': f'https://edge.forgecdn.net/files/{f["id"] // 1000}/{f["id"] % 1000}/{urllib.parse.quote(f["fileName"])}'}]}
                for f in files if mc in f['gameVersions'] and 'NeoForge' in f['gameVersions']]
    pinned = next((v for v in versions if v['id'] == mod['curseforge_file']), None)
    if not pinned:
        raise RuntimeError('the pinned file is no longer listed on CurseForge')
    allowed = ['release'] if pinned['version_type'] == 'release' else ['release', 'beta']
    later = [v for v in versions if v['version_type'] in allowed and v['date_published'] > pinned['date_published']]
    return pinned, max(later, key=lambda v: v['date_published'], default=None)


def newest(mod, mc):
    """Return (pinned version, newest version or None). Beta is offered only if a beta is pinned."""
    if mod.get('source') == 'curseforge':
        return newest_curseforge(mod, mc)
    q = urllib.parse.urlencode({'loaders': '["iris"]' if mod.get('kind') == 'shader' else '["neoforge"]', 'game_versions': json.dumps([mc]),
                                'include_changelog': 'false'})
    versions = fetch_json(f'https://api.modrinth.com/v2/project/{mod["name"]}/version?{q}')
    pinned = next((v for v in versions if any(f['hashes']['sha512'] == mod['sha512'] for f in v['files'])), None)
    if not pinned:
        raise RuntimeError('the pinned file is no longer listed on Modrinth for this Minecraft version')
    allowed = {'release': ['release']}.get(pinned['version_type'], ['release', 'beta'])
    later = [v for v in versions if v['version_type'] in allowed and v['date_published'] > pinned['date_published']]
    return pinned, max(later, key=lambda v: v['date_published'], default=None)


def newest_neoforge(main):
    def key(v):
        return [int(x) for x in re.findall(r'\d+', v)]
    prefix = main['minecraft_version'] + '.'
    all_v = fetch_json(MAVEN + '/api/maven/versions/releases/net/neoforged/neoforge')['versions']
    found = [v for v in all_v if re.fullmatch(re.escape(prefix) + r'\d+(-beta)?', v)]
    best = max(found, key=key, default=main['neoforge_version'])
    return best if key(best) > key(main['neoforge_version']) else None


def find_all(main, mods):
    """Return a list of (mod, pinned, newest, error)."""
    def one(m):
        try:
            return (m, *newest(m, main['minecraft_version']), None)
        except Exception as e:
            return (m, None, None, e)
    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(one, mods))


def same_content(a, b):
    """True if two jars differ only in their build manifest."""
    za, zb = (zipfile.ZipFile(io.BytesIO(x)) for x in (a, b))
    da, db = ({n: z.read(n) for n in z.namelist() if not n.endswith('/')} for z in (za, zb))
    return da.keys() == db.keys() and all(da[n] == db[n] for n in da if n != 'META-INF/MANIFEST.MF')


def accepts(spec, version):
    """Check a Maven version range such as [26.4,26.5). Other notations are accepted."""
    def key(v):
        return ([int(x) for x in re.findall(r'\d+', v)] + [0] * 6)[:6]
    parts = re.findall(r'([\[(])([^\])]*)([\])])', spec or '')
    if not parts:
        return True
    v = key(version)
    for left, body, right in parts:
        low, _, high = (x.strip() for x in body.partition(','))
        if ',' not in body:
            high = low
        if (not low or v > key(low) or (left == '[' and v == key(low))) and \
                (not high or v < key(high) or (right == ']' and v == key(high))):
            return True
    return False


def wrong_minecraft(jar, mc):
    """Return the Minecraft range a mod declares if it rules out this version. Listings can be wrong about this."""
    z = zipfile.ZipFile(io.BytesIO(jar))
    if 'META-INF/neoforge.mods.toml' not in z.namelist():
        return None
    deps = tomllib.loads(z.read('META-INF/neoforge.mods.toml').decode('utf-8', 'replace')).get('dependencies', {})
    for d in (x for group in (deps.values() if isinstance(deps, dict) else [deps]) for x in group):
        if d.get('modId') == 'minecraft' and d.get('type', 'required') == 'required' and not accepts(d.get('versionRange'), mc):
            return d['versionRange']
    return None


def curseforge_file(project, filename, jar):
    """Find the CurseForge file ID holding the same mod file."""
    def norm(s):
        return re.sub(r'[^a-z0-9.]', '', s.lower())
    base = f'https://www.curseforge.com/api/v1/mods/{project}/files'
    for page in range(3):
        files = fetch_json(f'{base}?pageIndex={page}&pageSize=50')['data']
        for f in files:
            if norm(f['fileName']) == norm(filename) or f['fileLength'] == len(jar):
                other = fetch(f'{base}/{f["id"]}/download')
                if other == jar or same_content(other, jar):
                    return f['id']
        if len(files) < 50:
            break
    return None


def save_previous():
    dest = os.path.join(PREVIOUS, time.strftime('%Y%m%d-%H%M%S'))
    os.makedirs(dest)
    for f in (MAIN, MODS):
        shutil.copy2(f, dest)
    return dest


def write(path, text):
    yaml.safe_load(text)  # never save a broken file
    with open(path + '.new', 'w') as f:
        f.write(text)
    shutil.copymode(path, path + '.new')
    os.replace(path + '.new', path)
