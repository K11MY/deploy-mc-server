"""List newer mod and NeoForge builds for the pinned Minecraft version. Changes nothing.

With --json FILE, writes them to a file for the Discord bot's weekly report instead.
"""
import json, os, sys, time
from . import modlib as m


def cli():
    main, mods = m.load()
    rows, errors, found = [], [], []
    for mod, _pinned, new, err in m.find_all(main, mods):
        if err:
            errors.append(f'  {mod["name"]}: {err}')
        elif new:
            found.append({'name': mod['name'], 'side': mod['side'], 'old': mod['version'], 'new': new['version_number']})
            if mod.get('source') == 'curseforge':
                link = f'https://www.curseforge.com/minecraft/mc-mods/{mod["name"]}/files/{new["id"]}'
            else:
                link = f'https://modrinth.com/mod/{mod["name"]}/version/{new["id"]}'
            rows.append(f'  {mod["name"]} ({mod["side"]}): {mod["version"]} -> {new["version_number"]} '
                        f'[{new["version_type"]}, {new["date_published"][:10]}]\n      {link}')
    neo = None
    try:
        neo = m.newest_neoforge(main)
    except Exception as e:
        errors.append(f'  neoforge: {e}')
    if '--json' in sys.argv[1:-1]:
        path = sys.argv[sys.argv.index('--json') + 1]
        with open(path + '.new', 'w') as f:
            json.dump({'time': time.time(), 'mods': found, 'neoforge': neo and {'old': main['neoforge_version'], 'new': neo}, 'unchecked': len(errors)}, f)
        os.chmod(path + '.new', 0o644)
        os.replace(path + '.new', path)
        return
    print(f'Minecraft {main["minecraft_version"]}: {len(rows)} of {len(mods)} mods have updates')
    print('\n'.join(rows))
    if not any(e.startswith('  neoforge:') for e in errors):
        print(f'NeoForge: {main["neoforge_version"]} -> {neo}' if neo else f'NeoForge: {main["neoforge_version"]} is the newest')
    if errors:
        print('Could not check:\n' + '\n'.join(errors))
        sys.exit(1)


if __name__ == '__main__':
    cli()
