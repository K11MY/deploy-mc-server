"""Discord slash commands. They only read, except /restart and /update: they leave a request that the server machine acts on.

Used by bot.py when DISCORD_BOT_TOKEN is set. "python -m mcbot.slash --check" reads a token from stdin and prints the invite link.
"""
import asyncio, json, os, sys, time, urllib.error, urllib.request

RED, YELLOW, GREEN, BLUE, MAUVE = 0xe78284, 0xe5c890, 0xa6d189, 0x8caaee, 0xca9ee6
WARNING = os.environ.get('BOT_RESTART_WARNING', '5')   # minutes; the server machine does the counting
MEDALS = ('🥇', '🥈', '🥉')
TOP = {   # key in the statistics: (choice shown in Discord, how to print the value)
    'walked': ('Furthest travelled', lambda v: f'{v / 1000:.1f} km'),
    'mined': ('Most blocks mined', lambda v: f'{v:,}'),
    'mobs': ('Most mobs killed', lambda v: f'{v:,}'),
    'crafted': ('Most items crafted', lambda v: f'{v:,}'),
    'jumps': ('Most jumps', lambda v: f'{v:,}'),
    'fish': ('Most fish caught', lambda v: f'{v:,}'),
}


def build(state, status_file, state_file, safe, length, say):
    import discord
    from . import games
    from discord import app_commands
    client = discord.Client(intents=discord.Intents(guilds=True), allowed_mentions=discord.AllowedMentions.none())
    tree = app_commands.CommandTree(client)

    def read():
        try:
            with open(status_file) as f:
                s = json.load(f)
        except (OSError, ValueError):
            s = {}
        s['fresh'] = time.time() - s.get('time', 0) < 300
        s['up'] = bool(s['fresh'] and s.get('answers'))
        return s

    def online():
        return dict(state['online'])

    def card(title, text, colour=BLUE, footer=None):
        e = discord.Embed(title=title, description=text[:4000], colour=colour)
        return e.set_footer(text=footer) if footer else e

    def ranking(title, key, show, empty):
        people = sorted(((p.get(key, 0), n) for n, p in read().get('people', {}).items() if p.get(key)), reverse=True)[:10]
        lines = [f'{MEDALS[i] if i < 3 else f"{i + 1}."} **{safe(n)}**: {show(v)}' for i, (v, n) in enumerate(people)]
        return card(title, '\n'.join(lines) or empty, MAUVE, 'The game saves these numbers every few minutes')

    async def names(interaction, typed):
        return [app_commands.Choice(name=n, value=n) for n in sorted(read().get('people', {}), key=str.lower) if typed.lower() in n.lower()][:25]

    def find(name):
        for n, p in read().get('people', {}).items():
            if n.lower() == name.strip().lower():
                return n, p
        return None, None

    async def is_owner(user):
        """Only the Discord account that owns this bot. Names can be copied, so they are never used for this."""
        if not hasattr(client, 'owners'):
            app = await client.application_info()
            client.owners = {app.team.owner_id} if app.team else {app.owner.id}
        return user.id in client.owners

    unknown = card('Player not found', 'Pick a name from the list that appears as you type.', RED)

    @tree.command(description='Is the server up, and how is it doing?')
    async def status(interaction: discord.Interaction):
        s = read()
        if not s['fresh']:
            return await interaction.response.send_message(embed=card('⚠️ Unknown', 'I am not getting updates from the server machine.', YELLOW))
        if s['up']:
            title, colour = '🟢 The server is running', GREEN
        elif s['state'] == 'backup':
            title, colour = '💾 Backing up; back in a moment', YELLOW
        elif s['state'] in ('active', 'activating') and s['uptime'] < 300:
            title, colour = '🟡 The server is starting', YELLOW
        elif s['state'] == 'active':
            title, colour = '🔴 The server is not answering', RED
        else:
            title, colour = '🔴 The server is off', RED
        e = discord.Embed(title=title, colour=colour)
        if s['up']:
            e.add_field(name='Players', value=f'{s["players"]} of {s.get("max_players", "?")}')
            e.add_field(name='Up for', value=length(s['uptime']))
            e.add_field(name='Lag warnings', value=str(s['lag']))
            e.add_field(name='Memory', value=f'{s.get("memory_gb", 0):.1f} GB')
        if s.get('backup'):
            e.add_field(name='Last backup', value=f'{length(s["backup"]["age"])} ago' + ('' if s['backup']['result'] == 'success' else ' (failed)'))
        if s.get('version'):
            e.add_field(name='Version', value=s['version'])
        await interaction.response.send_message(embed=e)

    @tree.command(description='Who is online right now?')
    async def who(interaction: discord.Interaction):
        if not read()['up']:
            return await interaction.response.send_message(embed=card('🔴 Nobody', 'The server is not running right now. Try /status.', RED))
        now, people = time.time(), state.get('since', {})
        lines = [f'🟢 **{safe(n)}**, for {length(now - people.get(n, t))}' for n, t in sorted(online().items(), key=lambda x: people.get(x[0], x[1]))]
        await interaction.response.send_message(embed=card(f'{len(lines)} online' if lines else 'Nobody is online', '\n'.join(lines) or 'Be the first!', GREEN if lines else BLUE))

    @tree.command(description='Who has played the most?')
    async def playtime(interaction: discord.Interaction):
        await interaction.response.send_message(embed=ranking('⏱️ Play time', 'played', length, 'Nobody has played yet.'))

    @tree.command(description='Who has died the most?')
    async def deaths(interaction: discord.Interaction):
        await interaction.response.send_message(embed=ranking('💀 Deaths', 'deaths', lambda v: f'{v:,}', 'Nobody has died yet. Suspicious.'))

    @tree.command(description='More leaderboards: travel, mining, mobs, crafting, jumping, fishing')
    @app_commands.describe(what='Which leaderboard')
    @app_commands.choices(what=[app_commands.Choice(name=label, value=key) for key, (label, _) in TOP.items()])
    async def top(interaction: discord.Interaction, what: app_commands.Choice[str]):
        label, show = TOP[what.value]
        await interaction.response.send_message(embed=ranking('🏅 ' + label, what.value, show, 'Nothing yet.'))

    @tree.command(description='Achievements: a leaderboard, or one player\'s list')
    @app_commands.describe(player='Leave empty for the leaderboard')
    @app_commands.autocomplete(player=names)
    async def achievements(interaction: discord.Interaction, player: str | None = None):
        if not player:
            return await interaction.response.send_message(embed=ranking('🏆 Achievements', 'achieved', lambda v: f'{v:,}', 'None earned yet.'))
        name, p = find(player)
        if not name:
            return await interaction.response.send_message(embed=unknown, ephemeral=True)
        lines = [f'{"🌟" if a["frame"] == "challenge" else "🎯" if a["frame"] == "goal" else "🏆"} **{safe(a["title"])}** <t:{a["time"]}:R>'
                 + (f'\n-# {safe(a["about"])}' if a['about'] else '') for a in p['achievements'][:12]]
        more = p['achieved'] - len(lines)
        await interaction.response.send_message(embed=card(f'🏆 {name}: {p["achieved"]} achievements', '\n'.join(lines) or 'None earned yet.', MAUVE, f'And {more} older ones' if more > 0 else None))

    @tree.command(description='Everything about one player')
    @app_commands.describe(player='Player name')
    @app_commands.autocomplete(player=names)
    async def player(interaction: discord.Interaction, player: str):
        name, p = find(player)
        if not name:
            return await interaction.response.send_message(embed=unknown, ephemeral=True)
        e = discord.Embed(title=name, description='🟢 Online now' if name in online() and read()['up'] else '⚫ Offline', colour=MAUVE)
        e.add_field(name='Play time', value=length(p['played']))
        e.add_field(name='Deaths', value=f'{p["deaths"]:,}')
        e.add_field(name='Achievements', value=f'{p["achieved"]:,}')
        for key, (label, show) in TOP.items():
            e.add_field(name=label.split(' ', 1)[1].capitalize(), value=show(p[key]))
        await interaction.response.send_message(embed=e)

    request = os.path.join(os.path.dirname(state_file), 'restart')

    async def follow(interaction, asked, wait):
        """Report when the server is back. It takes a minute or two."""
        while time.time() - asked < 800:   # Discord lets this message change for 15 minutes
            await asyncio.sleep(10)
            s = read()
            if os.path.exists(request) and time.time() - asked > 60:
                os.remove(request)   # so that it cannot restart the server hours later
                return await interaction.edit_original_response(embed=card('⚠️ No restart', 'The server machine did not pick up the request.', YELLOW))
            if s['up'] and s['time'] > asked and s['uptime'] < s['time'] - asked + 5:
                return await interaction.edit_original_response(embed=card('✅ The server is back', f'It took about {length(time.time() - asked)}, warning included.' if wait else 'You can join again.', GREEN))
        await interaction.edit_original_response(embed=card('⚠️ Not back yet', 'The server has not come back yet. Check /status.', RED))

    def updating():
        try:
            with open(os.path.join(os.path.dirname(status_file), 'update-result.json')) as f:
                r = json.load(f)
        except (OSError, ValueError):
            return False
        return r['state'] == 'running' and time.time() - r['time'] < 3600

    @tree.command(description='Restart the Minecraft server (only for the bot\'s owner)')
    async def restart(interaction: discord.Interaction):
        if not await is_owner(interaction.user):
            return await interaction.response.send_message('Only the owner of this bot can restart the server.', ephemeral=True)
        s = read()
        if s.get('state') == 'backup':
            return await interaction.response.send_message('A backup is running, and the server starts again after it. Try /status in a minute.', ephemeral=True)
        if updating():
            return await interaction.response.send_message('An update is being installed. I will send you a private message when it is done.', ephemeral=True)
        if s['up'] and s['uptime'] < 180:
            return await interaction.response.send_message('The server started only a few minutes ago.', ephemeral=True)
        people = sorted(online(), key=str.lower) if s['up'] else []
        view = discord.ui.View(timeout=60)
        warn = discord.ui.Button(label='Warn players, then restart', emoji='⏳', style=discord.ButtonStyle.primary)
        yes = discord.ui.Button(label='Restart now', emoji='🔄', style=discord.ButtonStyle.danger)
        no = discord.ui.Button(label='Cancel', style=discord.ButtonStyle.secondary)

        async def begin(click, wait):
            if not await is_owner(click.user):
                return
            view.stop()
            asked = time.time()
            with open(request + '.new', 'w') as f:
                f.write('warn' if wait else 'now')
            os.replace(request + '.new', request)
            say('Restart requested on Discord')
            first = f'Players see a countdown of {WARNING} minutes in the game. ' if wait else ''
            await click.response.edit_message(embed=card('🔄 Restarting', first + 'The world is saved first. I will update this message when the server is back.', YELLOW), view=None)
            client.following = asyncio.create_task(follow(click, asked, wait))

        async def go(click):
            await begin(click, False)

        async def go_later(click):
            await begin(click, True)

        async def cancel(click):
            view.stop()
            await click.response.edit_message(embed=card('Cancelled', 'Nothing was restarted.'), view=None)
        warn.callback, yes.callback, no.callback = go_later, go, cancel
        for item in ([warn] if people else []) + [yes, no]:
            view.add_item(item)
        text = f'**{len(people)} online** will be disconnected: {", ".join(safe(n) for n in people)}.' if people else 'Nobody is online.'
        await interaction.response.send_message(embed=card('Restart the server?', text + ' It takes a minute or two.', YELLOW), view=view, ephemeral=True)

    wish = os.path.join(os.path.dirname(state_file), 'update')

    async def picked_up(interaction):
        """The result comes as a private message from bot.py, because it can take longer than Discord lets this message change."""
        await asyncio.sleep(60)
        if os.path.exists(wish):
            os.remove(wish)   # so that it cannot start hours later
            await interaction.edit_original_response(embed=card('⚠️ No update', 'The server machine did not pick up the request.', YELLOW))

    def beside(name):
        try:
            with open(os.path.join(os.path.dirname(status_file), name)) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def change(m):
        name = f'[{safe(m["name"])}]({m["link"]})' if m.get('link') else safe(m['name'])
        return f'- {name}: {safe(m["old"])} → {safe(m["new"])}' + ('' if m['side'] == 'server' else ' 📦')

    async def ask_host(click, what, title, text):
        with open(wish + '.new', 'w') as f:
            json.dump(what, f)
        os.replace(wish + '.new', wish)
        await click.response.edit_message(embed=card(title, text, YELLOW), view=None)
        client.following = asyncio.create_task(picked_up(click))

    def buttons(*items):
        """A view whose buttons only work for the owner."""
        view = discord.ui.View(timeout=300)
        for item, do in items:
            async def pressed(click, do=do):
                if await is_owner(click.user):
                    await do(click)
            item.callback = pressed
            view.add_item(item)
        return view

    async def cancel(click):
        await click.response.edit_message(embed=card('Cancelled', 'Nothing was changed.'), view=None)

    def no():
        return discord.ui.Button(label='Cancel', style=discord.ButtonStyle.secondary), cancel

    def choose_updates():
        """What to show for picking updates: an embed, and buttons if there is anything to pick."""
        u = beside('updates.json')
        if not u:
            return card('No list yet', 'The server machine looks for updates every six hours.', YELLOW), None
        checked = f'Checked {length(max(0, time.time() - u["time"]))} ago'
        mods = u['mods'][:24]   # Discord can list 25
        neo = u['neoforge'] and {'name': 'NeoForge', 'side': 'both', **u['neoforge']}
        if not mods and not neo:
            return card('Everything is up to date', 'There is nothing to install.', GREEN, checked), None
        chosen = [m['name'] for m in mods]
        options = [discord.SelectOption(label=m['name'][:100], value=m['name'][:100], description=f'{m["old"]} → {m["new"]}'[:100], default=True) for m in mods]
        if neo:   # not chosen for you: it is a beta, and mods rarely need the newest
            options.append(discord.SelectOption(label='NeoForge', value='neoforge', description=f'{neo["old"]} → {neo["new"]}'[:100]))
        menu = discord.ui.Select(placeholder='Choose what to test', min_values=1, max_values=len(options), options=options)

        async def pick(click):
            chosen[:] = menu.values
            await click.response.defer()

        async def test(click):
            if not chosen:
                return await click.response.send_message('Choose something in the list first.', ephemeral=True)
            say('Test of updates requested on Discord: ' + ', '.join(chosen))
            await ask_host(click, {'do': 'test', 'mods': list(chosen)}, '🧪 Testing ' + ', '.join(chosen)[:200],
                           'GitHub now installs these on a clean machine and starts a real server. Your own server is not changed.\n'
                           'I will send you a private message with the result, normally within 15 minutes.')
        lines = [*map(change, mods)]
        if len(u['mods']) > 24:
            lines.append(f'- ...and {len(u["mods"]) - 24} more, next time')
        if neo:
            lines.append(change(neo) + ' (beta; only if a mod needs it)')
        lines.append('\n📦 = players need it too, so everyone needs a new pack.\nThe links show what changed. Nothing is installed until the test has passed and you say so.')
        text = '\n'.join(lines)
        return card('Which updates do you want to test?', text if len(text) < 4000 else text[:3900].rsplit('\n', 1)[0], BLUE, checked), \
            buttons((menu, pick), (discord.ui.Button(label='Test these', emoji='🧪', style=discord.ButtonStyle.primary), test), no())

    async def choose_again(click):
        embed, view = choose_updates()
        await click.response.edit_message(embed=embed, view=view)

    @tree.command(description='Test and install mod updates (only for the bot\'s owner)')
    async def update(interaction: discord.Interaction):
        async def show(embed, view=None):
            await interaction.response.send_message(embed=embed, ephemeral=True, **({'view': view} if view else {}))
        if not await is_owner(interaction.user):
            return await interaction.response.send_message('Only the owner of this bot can update the server.', ephemeral=True)
        if updating():
            return await interaction.response.send_message('An update is already being installed. I will send you a private message when it is done.', ephemeral=True)
        s, t = read(), beside('update-test.json')
        if s.get('state') == 'backup':
            return await interaction.response.send_message('A backup is running. Try again in a few minutes.', ephemeral=True)
        other = discord.ui.Button(label='Choose again', style=discord.ButtonStyle.secondary), choose_again
        if t.get('state') == 'testing':
            return await show(card('🧪 GitHub is still testing', '\n'.join([*map(change, t['mods'][:25]), '', f'Started {length(time.time() - t["since"])} ago. I will send you a private message with the result.']), YELLOW),
                              buttons(other, no()))
        if t.get('state') == 'passed':
            people = sorted(online(), key=str.lower) if s['up'] else []
            who = f'**{len(people)} online:** {", ".join(safe(n) for n in people)}. They see a countdown of {WARNING} minutes in the game first.' if people else 'Nobody is online.'

            async def install(click):
                say('Update requested on Discord')
                await ask_host(click, {'do': 'install'}, '⬆️ Installing', (f'Players see a countdown of {WARNING} minutes first. ' if people else '')
                               + 'The world is backed up, and if the new versions do not start, the old ones are put back.\nI will send you a private message when it is done.')
            pack = f'📦 **Everyone needs pack version {t["pack"]} afterwards.** I will send you the file.' if t['pack'] else 'Players do not need to change anything.'
            return await show(card('✅ Tested. Install these?', '\n'.join([*map(change, t['mods'][:25]), '', pack, who]), GREEN, f'Passed {length(time.time() - t["time"])} ago'),
                              buttons((discord.ui.Button(label='Install now', emoji='⬆️', style=discord.ButtonStyle.danger), install), other, no()))
        await show(*choose_updates())

    games.add(tree, status_file, os.path.join(os.path.dirname(state_file), 'games.json'), safe, say)

    @tree.error
    async def failed(interaction, error):
        say(f'Command failed: {error!r}')
        if not interaction.response.is_done():
            await interaction.response.send_message('Sorry, that did not work.', ephemeral=True)

    async def presence():
        """Show who is online in Discord's member list."""
        shown = None
        while True:
            people = sorted(online(), key=str.lower)
            text = (', '.join(people) if len(people) < 5 else f'{len(people)} players') if people else 'an empty server'
            want = (text[:120], discord.Status.online if people else discord.Status.idle) if read()['up'] else ('the server is down', discord.Status.dnd)
            if want != shown and client.is_ready():
                try:
                    await client.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name=want[0]), status=want[1])
                    shown = want
                except Exception as e:
                    say(f'Could not update the presence: {type(e).__name__}')
            await asyncio.sleep(15)

    async def register(guild):
        """Commands added to a server show up at once; ones added everywhere wait until people restart Discord."""
        try:
            tree.copy_global_to(guild=guild)
            await tree.sync(guild=guild)
            return True
        except discord.HTTPException as e:
            say(f'Could not add the commands to a server: HTTP {e.status}')
            return False

    @client.event
    async def setup_hook():
        client.presence_task = asyncio.create_task(presence())

    @client.event
    async def on_guild_join(guild):
        await register(guild)

    @client.event
    async def on_ready():
        if not getattr(client, 'registered', False):   # this also runs after every reconnect
            client.registered = True
            if all([await register(g) for g in client.guilds]) and client.guilds:
                await client.http.bulk_upsert_global_commands(client.application_id, [])   # or each command would be listed twice
        say(f'Commands are ready in {len(client.guilds)} Discord server(s)')

    return client, tree


def run(token, *args):
    """Runs in its own thread, so a problem here never stops the alerts."""
    say, wait = args[-1], 15
    while True:
        began = time.time()
        try:
            client, _ = build(*args)

            async def go():
                async with client:
                    await client.start(token)
            asyncio.run(go())
        except Exception as e:
            if type(e).__name__ == 'LoginFailure':
                return say('Discord refused the bot token; run "just discord-bot" again. Posting still works.')
            say(f'Commands stopped ({type(e).__name__}); trying again')
        wait = 15 if time.time() - began > 600 else min(600, wait * 2)
        time.sleep(wait)


def check(token):
    def get(path):
        r = urllib.request.Request('https://discord.com/api/v10' + path, headers={'Authorization': 'Bot ' + token, 'User-Agent': 'DiscordBot (https://discord.com, 1.0)'})
        with urllib.request.urlopen(r, timeout=15) as f:
            return json.load(f)
    try:
        app = get('/oauth2/applications/@me')
    except urllib.error.HTTPError as e:
        sys.exit('Discord does not accept that token.' if e.code == 401 else f'Discord answered with HTTP {e.code}.')
    except (OSError, ValueError) as e:
        sys.exit(f'Could not ask Discord: {type(e).__name__}')
    print(f'Token accepted for "{app["name"]}". Open this link to add it to your Discord server:')
    print(f'  https://discord.com/oauth2/authorize?client_id={app["id"]}&scope=bot+applications.commands&permissions=0')


if __name__ == '__main__' and '--check' in sys.argv:
    check(sys.stdin.readline().strip())
