"""Show or change the Discord bot's time zone in vars/main.yml. Exits with 3 if nothing changed."""
import datetime, re, sys, zoneinfo
from .modlib import MAIN

SHORT = {'AEDT': 'Australia/Sydney', 'AEST': 'Australia/Brisbane', 'ACDT': 'Australia/Adelaide', 'ACST': 'Australia/Darwin', 'AWST': 'Australia/Perth', 'UTC': 'UTC'}
LINE = re.compile(r'^(bot_timezone: *)(\S+)', re.M)


def cli():
    with open(MAIN) as f:
        text = f.read()
    old = LINE.search(text)[2].strip('"\'')
    asked = sys.argv[1] if len(sys.argv) > 1 else ''
    known = {z.lower(): z for z in zoneinfo.available_timezones() if '/' in z}
    new = SHORT.get(asked.upper()) or known.get(asked.lower().replace(' ', '_')) if asked else old
    if not new:
        sys.exit(f'Unknown time zone: {asked}. Use {", ".join(SHORT)}, or a city such as Australia/Melbourne.')
    now = datetime.datetime.now(zoneinfo.ZoneInfo(new))
    print(f'Time zone: {new}, now {now:%H:%M %Z}')
    if asked.upper() == 'AEDT':
        print('It changes to AEST and back by itself with daylight saving.')
    elif asked.upper() == 'AEST':
        print('This stays on AEST all year. For Sydney or Melbourne use AEDT, which switches by itself.')
    if new == old:
        sys.exit(3)
    with open(MAIN, 'w') as f:
        f.write(LINE.sub(lambda m: m[1] + new, text, count=1))


if __name__ == '__main__':
    cli()
