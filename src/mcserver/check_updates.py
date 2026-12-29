"""List newer mod and NeoForge builds for the pinned Minecraft version. Changes nothing."""
import sys
from . import modlib as m


def cli():
    main, mods = m.load()
    rows, errors = [], []
    for mod, _pinned, new, err in m.find_all(main, mods):
        if err:
            errors.append(f'  {mod["name"]}: {err}')
        elif new:
            if mod.get('source') == 'curseforge':
                link = f'https://www.curseforge.com/minecraft/mc-mods/{mod["name"]}/files/{new["id"]}'
            else:
                link = f'https://modrinth.com/mod/{mod["name"]}/version/{new["id"]}'
            rows.append(f'  {mod["name"]} ({mod["side"]}): {mod["version"]} -> {new["version_number"]} '
                        f'[{new["version_type"]}, {new["date_published"][:10]}]\n      {link}')
    print(f'Minecraft {main["minecraft_version"]}: {len(rows)} of {len(mods)} mods have updates')
    print('\n'.join(rows))
    try:
        neo = m.newest_neoforge(main)
        print(f'NeoForge: {main["neoforge_version"]} -> {neo}' if neo else f'NeoForge: {main["neoforge_version"]} is the newest')
    except Exception as e:
        errors.append(f'  neoforge: {e}')
    if errors:
        print('Could not check:\n' + '\n'.join(errors))
        sys.exit(1)


if __name__ == '__main__':
    cli()
