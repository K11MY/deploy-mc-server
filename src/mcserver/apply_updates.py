"""Update the pinned versions in vars/. The server is not touched until upgrade.yml runs.

  apply-updates jade spark     update these mods
  apply-updates --all          update every mod
  apply-updates --neoforge     update NeoForge (can be combined with the above)
  apply-updates --undo         put back the versions from before the last change
"""
import argparse, hashlib, json, os, re, shutil, sys
from . import modlib as m


def cli():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('mods', nargs='*')
    p.add_argument('--all', action='store_true')
    p.add_argument('--neoforge', action='store_true')
    p.add_argument('--undo', action='store_true')
    a = p.parse_args()

    if a.undo:
        if a.mods or a.all or a.neoforge:
            p.error('--undo cannot be combined with other options')
        saved = sorted(os.listdir(m.PREVIOUS)) if os.path.isdir(m.PREVIOUS) else []
        if not saved:
            sys.exit('Nothing to undo')
        last = os.path.join(m.PREVIOUS, saved[-1])
        for name, dest in (('main.yml', m.MAIN), ('mods.yml', m.MODS)):
            shutil.copy2(os.path.join(last, name), dest)
        shutil.rmtree(last)
        print(f'Restored the versions from {saved[-1]}')
        sys.exit()
    if not (a.mods or a.all or a.neoforge):
        p.error('name some mods, or use --all, --neoforge or --undo')

    main, mods = m.load()
    names = {x['name'] for x in mods}
    if set(a.mods) - names:
        p.error('not in vars/mods.yml: ' + ', '.join(sorted(set(a.mods) - names)))
    wanted = [x for x in mods if a.all or x['name'] in a.mods]
    text, main_text = open(m.MODS).read(), open(m.MAIN).read()
    done, skipped = [], []

    def update(mod, new):
        """Return the changed fields for one mod, or raise with the reason it can't be updated."""
        deps = [d['project_id'] for d in new['dependencies'] if d['dependency_type'] == 'required' and d.get('project_id')]
        slugs = [m.fetch_json(f'https://api.modrinth.com/v2/project/{d}')['slug'] for d in deps]
        missing = [s for s in slugs if s not in names]
        if missing:
            raise RuntimeError('needs a mod that is not on the list: ' + ', '.join(missing))
        f = next((x for x in new['files'] if x['primary']), new['files'][0])
        if os.path.basename(f['filename']) != f['filename'] or not f['filename'].endswith('.zip' if mod.get('kind') == 'shader' else '.jar'):
            raise RuntimeError('unexpected file name ' + f['filename'])
        jar = m.fetch(f['url'])
        sha512 = hashlib.sha512(jar).hexdigest()
        if sha512 != f['hashes'].get('sha512', sha512):  # CurseForge gives no checksum to compare with
            raise RuntimeError('the download does not match its checksum')
        bad = m.wrong_minecraft(jar, main['minecraft_version'])
        if bad:
            raise RuntimeError(f'its file only accepts Minecraft {bad}, whatever Modrinth says')
        out = {'version': json.dumps(new['version_number']), 'file': json.dumps(f['filename']), 'url': json.dumps(f['url']),
               'size': len(jar), 'sha1': hashlib.sha1(jar).hexdigest(), 'sha512': sha512}
        if mod['side'] != 'server':
            cf = f.get('curseforge_file') or m.curseforge_file(mod['curseforge_project'], f['filename'], jar)
            if not cf:
                raise RuntimeError('this version is not on CurseForge yet, so the CurseForge pack would not match')
            out['curseforge_file'] = cf
        return out

    for mod, _pinned, new, err in m.find_all(main, wanted):
        name = mod['name']
        try:
            if err:
                raise err
            if not new:
                continue
            fields = update(mod, new)
        except Exception as e:
            skipped.append(f'  {name}: {e}')
            continue
        start = text.index(f'  - name: {name}\n')
        end = text.find('  - name: ', start + 5)
        end = len(text) if end < 0 else end
        block = text[start:end]
        for k, v in fields.items():
            block, n = re.subn(rf'(?m)^    {k}: .*$', lambda _: f'    {k}: {v}', block)
            if n != 1:
                sys.exit(f'{name}: expected one "{k}" line in vars/mods.yml; nothing was changed')
        text = text[:start] + block + text[end:]
        done.append(f'  {name}: {mod["version"]} -> {new["version_number"]}' + ('' if mod['side'] == 'server' else '  (players need the new pack)'))

    if a.neoforge:
        try:
            neo = m.newest_neoforge(main)
            if neo:
                sha = m.fetch(f'{m.MAVEN}/releases/net/neoforged/neoforge/{neo}/neoforge-{neo}-installer.jar.sha256').decode().strip()
                if not re.fullmatch('[0-9a-f]{64}', sha):
                    raise RuntimeError('unexpected checksum from the NeoForge site')
                for k, v in (('neoforge_version', neo), ('neoforge_installer_sha256', sha)):
                    main_text, n = re.subn(rf'(?m)^{k}: .*$', f'{k}: "{v}"', main_text)
                    if n != 1:
                        sys.exit(f'expected one "{k}" line in vars/main.yml; nothing was changed')
                done.append(f'  NeoForge: {main["neoforge_version"]} -> {neo}  (players need the new pack)')
        except Exception as e:
            skipped.append(f'  neoforge: {e}')

    if done:
        m.save_previous()
        m.write(m.MODS, text)
        m.write(m.MAIN, main_text)
        print('Updated:\n' + '\n'.join(done) + '\nNext: review with "git diff", then run "just upgrade"')
    else:
        print('No updates applied')
    if skipped:
        print('Skipped:\n' + '\n'.join(skipped))
        sys.exit(1)


if __name__ == '__main__':
    cli()
