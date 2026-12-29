"""The daily games: /whereisthis, /playerdle, /whodidmore and /games. The server machine makes the puzzles; this file runs the play."""
import datetime, json, math, os, re, zoneinfo

GUESSES, CLOSE = 5, 64
ZONE = zoneinfo.ZoneInfo(os.environ.get('BOT_TIMEZONE', 'UTC'))
ARROWS = ('⬆️', '↗️', '➡️', '↘️', '⬇️', '↙️', '⬅️', '↖️')   # north first, clockwise
BLUE, GREEN, RED, MAUVE = 0x8caaee, 0xa6d189, 0xe78284, 0xca9ee6
MEDALS = ('🥇', '🥈', '🥉')


class Store:
    """Who has played what. Only the Discord thread writes this file."""
    def __init__(self, path, say):
        self.path, self.say = path, say
        try:
            with open(path) as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault('people', {})
        self.data.setdefault('days', {})

    def save(self):
        try:
            with open(self.path + '.new', 'w') as f:
                json.dump(self.data, f)
            os.replace(self.path + '.new', self.path)
        except OSError as e:
            self.say(f'Could not save the games: {e.strerror}')

    def play(self, number, user, game):
        """This person's play of one of today's games."""
        days = self.data['days']
        day = days.setdefault(str(number), {})
        for old in sorted(days, key=int)[:-3]:
            del days[old]
        return day.setdefault(str(user.id), {}).setdefault(game, {'points': None, 'guesses': [], 'clues': 1})

    def finish(self, number, user, play, points):
        play['points'] = points
        p = self.data['people'].setdefault(str(user.id), {'points': 0, 'games': 0, 'streak': 0, 'last': 0})
        if p['last'] != number:
            p['streak'] = p['streak'] + 1 if p['last'] == number - 1 else 1
        p.update(name=user.display_name, points=p['points'] + points, games=p['games'] + 1, last=number)


def date():
    return datetime.datetime.now(ZONE).strftime('%Y-%m-%d')


def current(folder):
    """Today's games. At midnight this changes to the ones prepared for the new day, whatever the server machine is doing."""
    day = date()
    for name in ('games.json', 'next.json'):
        try:
            with open(os.path.join(folder, name)) as f:
                g = json.load(f)
        except (OSError, ValueError):
            continue
        if g.get('day', '') >= day:   # later than today only just after the time zone was changed
            return g
    return {}


def judge(x, z, puzzle):
    """How far a guess is from the middle of the map, and which way to go."""
    dx, dz = puzzle['x'] - x, puzzle['z'] - z
    return math.hypot(dx, dz), ARROWS[round(math.degrees(math.atan2(dx, -dz)) / 45) % 8]


def square(far):
    return '🟩' if far <= CLOSE else '🟨' if far <= 200 else '🟧' if far <= 500 else '🟥'


def points_text(n):
    return f'{n} point{"" if n == 1 else "s"}'


def add(tree, status_file, state_file, safe, say):
    import discord
    folder = os.path.dirname(status_file)
    store = Store(state_file, say)

    def today():
        return current(folder)

    async def closed(interaction, text='That puzzle has ended. Run the command again for the new one.'):
        await interaction.response.send_message(text, ephemeral=True)

    class Share(discord.ui.Button):
        def __init__(self, text):
            super().__init__(label='Share my result', emoji='📣', style=discord.ButtonStyle.success)
            self.text = text

        async def callback(self, interaction):
            self.disabled, self.label = True, 'Shared'
            await interaction.response.edit_message(view=self.view)
            await interaction.followup.send(f'**{safe(interaction.user.display_name)}** {self.text}', allowed_mentions=discord.AllowedMentions.none())

    # ---- Where Is This? ----
    def where_card(g, play):
        w, done = g['where'], play['points'] is not None
        lines = [f'`{i}.` {square(d)} X {x}, Z {z}: ' + ('found it!' if d <= CLOSE else f'{"under 50" if d < 75 else f"about {round(d / 50) * 50:,}"} blocks off, go {a}') for i, (x, z, d, a) in enumerate(play['guesses'], 1)]
        if done:
            lines.append(f'\n**It was X {w["x"]}, Z {w["z"]}.** You got {points_text(play["points"])}.')
        else:
            a, b, c, d = w['range']
            lines.append(f'\nWhere in your world is this? You have **{GUESSES - len(play["guesses"])}** guesses left. Get within {CLOSE} blocks of the middle to win.\n'
                         f'-# North is up and the map is 128 blocks wide. Spawn is X {w["spawn"][0]}, Z {w["spawn"][1]}. Explored so far: X {a} to {b}, Z {c} to {d}. Press F3 in the game to see where you are.')
        colour = BLUE if not done else GREEN if play['points'] else RED
        return discord.Embed(title=f'🗺️ Where Is This? #{g["number"]}', description='\n'.join(lines), colour=colour).set_image(url='attachment://' + w['image'])

    def where_view(g, play):
        view = discord.ui.View(timeout=840)
        if play['points'] is not None:
            n = len(play['guesses']) if play['points'] else 'X'
            view.add_item(Share(f'played 🗺️ Where Is This? #{g["number"]}: {n}/{GUESSES}\n' + ' '.join(square(d) + ('' if d <= CLOSE else a) for _, _, d, a in play['guesses'])))
            return view
        button = discord.ui.Button(label='Guess', emoji='📍', style=discord.ButtonStyle.primary)

        async def ask(interaction):
            await interaction.response.send_modal(Where(g['number']))
        button.callback = ask
        view.add_item(button)
        return view

    class Where(discord.ui.Modal, title='Where is the middle of the map?'):
        x = discord.ui.TextInput(label='X (west is lower, east is higher)', placeholder='-224', max_length=9)
        z = discord.ui.TextInput(label='Z (north is lower, south is higher)', placeholder='-752', max_length=9)

        def __init__(self, number):
            super().__init__()
            self.number = number

        async def on_submit(self, interaction):
            g = today()
            if g.get('number') != self.number or not g.get('where'):
                return await closed(interaction)
            typed = [str(v).strip().replace('−', '-').replace(',', '') for v in (self.x, self.z)]
            if not all(re.fullmatch(r'-?[0-9]{1,8}', t) for t in typed):
                return await closed(interaction, 'Please type whole numbers, such as -224. That did not use up a guess.')
            play = store.play(self.number, interaction.user, 'where')
            if play['points'] is None:
                x, z = map(int, typed)
                far, arrow = judge(x, z, g['where'])
                play['guesses'].append([x, z, far, arrow])
                if far <= CLOSE:
                    store.finish(self.number, interaction.user, play, GUESSES + 1 - len(play['guesses']))
                elif len(play['guesses']) >= GUESSES:
                    store.finish(self.number, interaction.user, play, 0)
                store.save()
            await interaction.response.edit_message(embed=where_card(g, play), view=where_view(g, play))

    @tree.command(description='Daily game: find this place in our world')
    async def whereisthis(interaction: discord.Interaction):
        g = today()
        if not g.get('where'):
            return await closed(interaction, 'There is no map right now. Try again in a minute.' if not g else 'There is no map today. Try again tomorrow.')
        play = store.play(g['number'], interaction.user, 'where')
        await interaction.response.send_message(embed=where_card(g, play), view=where_view(g, play), file=discord.File(os.path.join(folder, g['where']['image'])), ephemeral=True)

    # ---- Playerdle ----
    def who_card(g, play):
        w, done = g['who'], play['points'] is not None
        lines = [f'`{i}.` {c}' for i, c in enumerate(w['clues'][:len(w['clues']) if done else play['clues']], 1)]
        if done:
            lines.append(f'\nYou said **{safe(play["guesses"][0])}**. ' + (f'**Correct!** You got {points_text(play["points"])}.' if play['points'] else f'**It was {safe(w["answer"])}.** No points today.'))
        else:
            lines.append(f'\nWhich player is this? You get **one guess**, worth **{points_text(len(w["clues"]) + 1 - play["clues"])}** now. Each extra clue costs a point.')
        return discord.Embed(title=f'🕵️ Playerdle #{g["number"]}', description='\n'.join(lines), colour=MAUVE if not done else GREEN if play['points'] else RED)

    def who_view(g, play, chosen=None):
        view, w, number = discord.ui.View(timeout=840), g['who'], g['number']
        if play['points'] is not None:
            result = f'🟩 with {play["clues"]} clue{"" if play["clues"] == 1 else "s"}, {points_text(play["points"])}' if play['points'] else '🟥 wrong guess'
            view.add_item(Share(f'played 🕵️ Playerdle #{number}: {result}'))
            return view

        def current(interaction):
            now = today()
            return (now, store.play(number, interaction.user, 'who')) if now.get('number') == number and now.get('who') else (None, None)
        select = discord.ui.Select(placeholder='Choose a player', options=[discord.SelectOption(label=n, value=n, default=n == chosen) for n in w['players']])

        async def choose(interaction):
            now, p = current(interaction)
            if not now:
                return await closed(interaction)
            await interaction.response.edit_message(embed=who_card(now, p), view=who_view(now, p, select.values[0]))
        select.callback = choose
        view.add_item(select)
        lock = discord.ui.Button(label=f'Lock in {chosen}' if chosen else 'Lock in', emoji='🔒', style=discord.ButtonStyle.primary, disabled=not chosen)

        async def answer(interaction):
            now, p = current(interaction)
            if not now:
                return await closed(interaction)
            if p['points'] is None:
                p['guesses'] = [chosen]
                store.finish(number, interaction.user, p, len(w['clues']) + 1 - p['clues'] if chosen == now['who']['answer'] else 0)
                store.save()
            await interaction.response.edit_message(embed=who_card(now, p), view=who_view(now, p))
        lock.callback = answer
        view.add_item(lock)
        if play['clues'] < len(w['clues']):
            shown = play['clues']
            more = discord.ui.Button(label='Another clue (-1 point)', emoji='🔎', style=discord.ButtonStyle.secondary)

            async def clue(interaction):
                now, p = current(interaction)
                if not now:
                    return await closed(interaction)
                if p['points'] is None and p['clues'] == shown:   # a double click costs only one clue
                    p['clues'] += 1
                    store.save()
                await interaction.response.edit_message(embed=who_card(now, p), view=who_view(now, p, chosen))
            more.callback = clue
            view.add_item(more)
        return view

    @tree.command(description='Daily game: guess the player from their real stats')
    async def playerdle(interaction: discord.Interaction):
        g = today()
        if not g.get('who'):
            return await closed(interaction, 'There is no Playerdle right now. Try again in a minute.' if not g else 'There is no Playerdle today. It needs at least two people who have played for 10 minutes.')
        play = store.play(g['number'], interaction.user, 'who')
        await interaction.response.send_message(embed=who_card(g, play), view=who_view(g, play), ephemeral=True)

    # ---- Who Did More? ----
    def winner(question):
        return max(question['values'], key=question['values'].get)

    def more_card(g, play):
        rounds, picks, done = g['more'], play['guesses'], play['points'] is not None
        lines = []
        for i, (q, name) in enumerate(zip(rounds, picks, strict=False), 1):
            unit = ' ' + q['unit'] if q['unit'] else ''
            numbers = ', '.join(f'{"**" if n == winner(q) else ""}{safe(n)} {v:,}{unit}{"**" if n == winner(q) else ""}' for n, v in sorted(q['values'].items(), key=lambda x: -x[1]))
            lines.append(f'{"✅" if name == winner(q) else "❌"} `{i}.` {q["question"]}\n-# You said {safe(name)}. {numbers}')
        lines.append(f'\nYou got **{play["points"]} of {len(rounds)}**.' if done else f'\n**Round {len(picks) + 1} of {len(rounds)}**\n### {rounds[len(picks)]["question"]}')
        return discord.Embed(title=f'⚖️ Who Did More? #{g["number"]}', description='\n'.join(lines), colour=BLUE if not done else GREEN if play['points'] * 2 > len(rounds) else RED)

    def more_view(g, play):
        view, rounds, number, turn = discord.ui.View(timeout=840), g['more'], g['number'], len(play['guesses'])
        if play['points'] is not None:
            view.add_item(Share(f'played ⚖️ Who Did More? #{number}: ' + ''.join('🟩' if n == winner(q) else '🟥' for q, n in zip(rounds, play['guesses'], strict=False)) + f' {play["points"]}/{len(rounds)}'))
            return view

        def choice(name):
            button = discord.ui.Button(label=name, style=discord.ButtonStyle.primary)

            async def choose(interaction):
                now = today()
                if now.get('number') != number or not now.get('more'):
                    return await closed(interaction)
                p = store.play(number, interaction.user, 'more')
                if len(p['guesses']) == turn:   # a double click must not answer the next round
                    p['guesses'].append(name)
                    if len(p['guesses']) == len(rounds):
                        store.finish(number, interaction.user, p, sum(n == winner(q) for q, n in zip(rounds, p['guesses'], strict=True)))
                    store.save()
                await interaction.response.edit_message(embed=more_card(now, p), view=more_view(now, p))
            button.callback = choose
            return button
        for name in rounds[turn]['values']:
            view.add_item(choice(name))
        return view

    @tree.command(description='Daily game: five questions about who in our group has done more')
    async def whodidmore(interaction: discord.Interaction):
        g = today()
        if not g.get('more'):
            return await closed(interaction, 'There are no questions right now. Try again in a minute.' if not g else 'There are no questions today. It needs at least two people who have played for 10 minutes.')
        play = store.play(g['number'], interaction.user, 'more')
        await interaction.response.send_message(embed=more_card(g, play), view=more_view(g, play), ephemeral=True)

    # ---- Leaderboard ----
    @tree.command(description='Leaderboard for the daily games')
    async def games(interaction: discord.Interaction):
        number = today().get('number') or max((p['last'] for p in store.data['people'].values()), default=0)
        people = sorted((p for p in store.data['people'].values() if p.get('name')), key=lambda p: -p['points'])[:10]
        lines = []
        for i, p in enumerate(people):
            streak = p['streak'] if p['last'] >= number - 1 else 0
            lines.append(f'{MEDALS[i] if i < 3 else f"{i + 1}."} **{safe(p["name"])}**: {points_text(p["points"])} in {p["games"]} game{"" if p["games"] == 1 else "s"}' + (f', 🔥 {streak} days' if streak > 1 else ''))
        e = discord.Embed(title='🎮 Daily games', description='\n'.join(lines) or 'Nobody has played yet. Be the first!', colour=MAUVE)
        await interaction.response.send_message(embed=e.set_footer(text='Play today with /whereisthis, /playerdle and /whodidmore'))
    return store
