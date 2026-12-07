#!/usr/bin/env python3
"""Turn a GitHub contribution graph into a little island village SVG, with a night version for dark mode.

    python village.py <github-username> [output.svg]
    python village.py --random [output.svg]
"""
import json
import math
import os
import random
import re
import sys
import urllib.error
import urllib.request
from html import escape
from pathlib import Path

S = 20  # tile size; the map is the contribution grid plus one tile of water on each side
BOARD = 52  # height of the strip under the map where the town board stands

# Flat colors only, no gradients or filters. Both palettes have the same list lengths, so tiles pick the same variant.
DAY = {
    'sea': '#8ad8e8', 'shallow': '#b4ecf2', 'wave': '#ffffff', 'sand': '#f7e8b5', 'cliff': '#c99a64',
    'grass': '#a5dc72', 'tuft': '#6fb34d', 'wood': '#9a6a43', 'wall': '#fff4dc', 'sail': '#ffffff',
    'lit': '#ffd76a', 'unlit': '#9cc3dd', 'shade': '#2c4a3a', 'text': '#fff4dc',
    'flowers': ['#ff8fa3', '#fff27a', '#ffffff'],
    'leaves': ['#5cb85c', '#6cc46a', '#4fa86a'],
    'roofs': ['#f07f6a', '#f7b267', '#e86a8a', '#7fa8e0'],
    'towers': [('#e9eef4', '#7fa8e0'), ('#f6e2c4', '#f07f6a'), ('#dfe9df', '#5cb85c')],  # (wall, roof)
}
NIGHT = {
    'sea': '#24406a', 'shallow': '#2f5684', 'wave': '#a9c2e6', 'sand': '#8e8467', 'cliff': '#5a4535',
    'grass': '#4c7a48', 'tuft': '#3a6238', 'wood': '#5e4330', 'wall': '#d6c9aa', 'sail': '#dfe5ee',
    'lit': '#ffd76a', 'unlit': '#2e405c', 'shade': '#050a14', 'text': '#f3e6c6', 'lamp': '#ffc95c',
    'flowers': ['#b5677a', '#c9c06a', '#c9ced6'],
    'leaves': ['#33643f', '#3b7046', '#2f5a3e'],
    'roofs': ['#b05a4c', '#b8834e', '#a54d68', '#566f9c'],
    'towers': [('#66748a', '#566f9c'), ('#857563', '#b05a4c'), ('#5f6f62', '#33643f')],
}


def sprites(t):
    """Reusable shapes drawn around their base point (0,0). Parts without a fill take the fill of the <use>."""
    shadow = f'fill="{t["shade"]}" opacity=".18"'
    return f'''
<g id="grass"><path d="M-3 0l-1-3.5M0 0v-4.5M3 0l1-3.5" fill="none" stroke="{t['tuft']}" stroke-width="1.4" stroke-linecap="round"/></g>
<g id="tree"><ellipse cx="2" rx="7" ry="2.2" {shadow}/><rect x="-1.5" y="-6" width="3" height="6" rx="1" fill="{t['wood']}"/><circle cy="-11" r="6.5"/><circle cx="-2.5" cy="-13" r="2.2" fill="#fff" opacity=".3"/></g>
<g id="house"><ellipse cx="2" rx="9" ry="2.4" {shadow}/><rect x="-6" y="-8" width="12" height="8" rx="1.5" fill="{t['wall']}"/><path d="M-8.5-7.2Q-9.2-8.2-8.2-9L-1-14.6Q0-15.4 1-14.6L8.2-9Q9.2-8.2 8.5-7.2Z"/><path d="M-1.6 0v-3.4a1.6 1.6 0 0 1 3.2 0V0z" fill="{t['wood']}"/><circle cx="-3.8" cy="-4.2" r="1.3" fill="{t['lit']}"/><circle cx="3.8" cy="-4.2" r="1.3" fill="{t['lit']}"/></g>
<g id="boat"><path d="M-7-3h14q0 3.5-4 3.5h-6q-4 0-4-3.5z"/><path d="M0-14v11" stroke="{t['wood']}" stroke-width="1.2"/><path d="M1-13.5v9.5h6z" fill="{t['sail']}"/><path d="M-1-10.5v6.5h-4.5z" fill="{t['sail']}"/></g>'''


# ---------- Getting the graph: a list of weeks, each a list of 7 day counts (None where the week has no such day) ----------

def http(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': 'contribution-village', **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as res:
        return res.read().decode()


QUERY = '''query ($login: String!) {
  user(login: $login) {
    login name
    contributionsCollection {
      totalCommitContributions totalPullRequestContributions totalIssueContributions
      totalPullRequestReviewContributions totalRepositoryContributions
      contributionCalendar { totalContributions weeks { contributionDays { weekday contributionCount } } }
    }
  }
}'''


def from_api(user, token):
    """The calendar plus a breakdown by kind of contribution, which only the GraphQL API has. The breakdown fills the town board."""
    body = json.dumps({'query': QUERY, 'variables': {'login': user}}).encode()
    try:
        res = json.loads(http('https://api.github.com/graphql', body, {'Authorization': f'Bearer {token}'}))
    except urllib.error.HTTPError as e:
        sys.exit(f'GitHub API: {e.code} {e.reason}')
    if res.get('errors'):
        sys.exit(f'GitHub API: {res["errors"][0]["message"]}')
    u = res['data']['user']
    c = u['contributionsCollection']
    grid = []
    for week in c['contributionCalendar']['weeks']:
        days = [None] * 7  # the first week can start mid-week, so each day is placed by its weekday
        for day in week['contributionDays']:
            days[day['weekday']] = day['contributionCount']
        grid.append(days)
    stats = {
        'name': u['name'] or u['login'],
        'total': c['contributionCalendar']['totalContributions'],
        'commits': c['totalCommitContributions'],
        'pull requests': c['totalPullRequestContributions'],
        'issues': c['totalIssueContributions'],
        'reviews': c['totalPullRequestReviewContributions'],
        'new repos': c['totalRepositoryContributions'],
    }
    return grid, stats


def from_page(user):
    """Every day on github.com/users/<user>/contributions has a tooltip like
    for="contribution-day-component-<weekday>-<week>" ...>3 contributions on ..."""
    try:
        html = http(f'https://github.com/users/{urllib.request.quote(user)}/contributions')
    except urllib.error.HTTPError as e:
        sys.exit(f'GitHub returned {e.code} for "{user}"')
    days = re.findall(r'contribution-day-component-(\d+)-(\d+)"[^>]*>(No|[\d,]+) contribution', html)
    if not days:
        sys.exit(f'No contributions found for "{user}"')
    grid = [[None] * 7 for _ in range(max(int(w) for _, w, _ in days) + 1)]
    for day, week, n in days:
        grid[int(week)][int(day)] = 0 if n == 'No' else int(n.replace(',', ''))
    return grid


def random_grid():
    """A made-up year. How busy each week is drifts from week to week, giving quiet stretches of sea and busy towns."""
    busy = random.random()  # the chance that a day has contributions
    grid = []
    for _ in range(53):
        busy = min(1, max(0, busy + random.random() * 0.8 - 0.4))
        grid.append([1 + int(random.random() ** 3 * 30 * busy) if random.random() < busy else 0 for _ in range(7)])
    return grid


def random_stats(grid):
    total = sum(n or 0 for week in grid for n in week)
    left = total
    stats = {'name': 'Random', 'total': total}
    for kind, share in [('pull requests', .1), ('issues', .06), ('reviews', .08), ('new repos', .01)]:
        stats[kind] = int(total * share * random.uniform(.5, 1.5))
        left -= stats[kind]
    stats['commits'] = max(0, left)
    return {k: stats[k] for k in ['name', 'total', 'commits', 'pull requests', 'issues', 'reviews', 'new repos']}


# ---------- Drawing ----------

def rand(w, d, k):
    """Deterministic per-tile randomness, so the same graph always gives the same village."""
    s = math.sin(w * 12.9898 + d * 78.233 + k * 37.719) * 43758.5453
    return s - math.floor(s)


def pick(items, r):
    return items[int(r * len(items))]


def tile(x, y, tl, tr, br, bl):
    """A land square. Each corner radius is 0 where it touches more land, so neighbouring tiles merge into islands."""
    r, b = x + S, y + S
    return (f'M{x + tl} {y}H{r - tr}Q{r} {y} {r} {y + tr}V{b - br}Q{r} {b} {r - br} {b}'
            f'H{x + bl}Q{x} {b} {x} {b - bl}V{y + tl}Q{x} {y} {x + tl} {y}Z')


def sprite(n, cx, by, r, t):
    jx = cx + round(r(1) * 4 - 2)  # nudge plants off the grid a little
    jy = by + round(r(2) * 4 - 2)
    if n == 1:
        flower = f'<circle cx="{jx + 5}" cy="{jy - 2}" r="1.5" fill="{pick(t["flowers"], r(5))}"/>' if r(4) < .35 else ''
        return f'<use href="#grass" x="{jx}" y="{jy}"/>{flower}'
    if n == 2:
        return f'<use href="#tree" x="{jx}" y="{jy}" fill="{pick(t["leaves"], r(3))}"/>'
    glow = f'<ellipse cx="{cx}" cy="{by}" rx="14" ry="6" fill="{t["lamp"]}" opacity=".22"/>' if 'lamp' in t else ''  # window light at night
    if n <= 5:
        return f'{glow}<use href="#house" x="{cx}" y="{by}" fill="{pick(t["roofs"], r(3))}"/>'
    return glow + building(n, cx, by, r, t)


def building(n, cx, by, r, t):
    """Busier days get taller buildings: 6-7 contributions is 2 floors, 16+ is 5."""
    floors = min(5, n // 4 + 1)
    h = floors * 5 + 2
    wall, roof = pick(t['towers'], r(3))
    windows = ''
    for i in range(floors * 3):
        color = t['lit'] if r(4 + i) < .6 else t['unlit']
        windows += f'<rect x="{i % 3 * 4 - 5}" y="{i // 3 * 5 + 2 - h}" width="2" height="3" rx=".6" fill="{color}"/>'
    return (f'<g transform="translate({cx} {by})"><ellipse cx="2" rx="10" ry="2.6" fill="{t["shade"]}" opacity=".18"/>'
            f'<rect x="-7" y="{-h}" width="14" height="{h}" rx="2" fill="{wall}"/>'
            f'<rect x="-8" y="{-h - 4}" width="16" height="5" rx="2" fill="{roof}"/>{windows}</g>')


SPEED = 8  # boat speed in pixels per second
BOB = 2.6  # seconds for one gentle bob up and down


def boat(w, d, lo, hi, r, t):
    """A boat that sails back and forth between the columns lo and hi of its row, then returns to where it started,
    so the loop is seamless. It eases into each turn and faces the way it's going."""
    cx, by = (w + 1) * S + S // 2, (d + 1) * S + 15 + round(r(2) * 4 - 2)
    # Stop 3px short of the end tiles' centres. The hull is 14px wide, so it stays 6px inside the water, clear of
    # the sand (which reaches 3px into neighbouring tiles) and of the next boat's stretch of water.
    right = max(0, (hi - w) * S - 3)
    left = min(0, (lo - w) * S + 3)
    points = [x for i, x in enumerate([0, right, left, 0]) if i == 0 or x != [0, right, left][i - 1]]
    hull = pick(t['roofs'], r(3))
    bob = (f'<animateTransform attributeName="transform" type="translate" values="0 0;0 -.8;0 0" dur="{BOB}s" '
           f'begin="-{r(6) * BOB:.2f}s" repeatCount="indefinite"/>')
    if len(points) < 2:  # boxed in, so it just bobs where it is
        return f'<g transform="translate({cx} {by})"><g>{bob}<use href="#boat" fill="{hull}"/></g></g>'

    legs = list(zip(points, points[1:]))
    total = sum(abs(b - a) for a, b in legs)
    times, so_far = [0], 0
    for a, b in legs:
        so_far += abs(b - a)
        times.append(so_far / total)
    dur = f'{total / SPEED:.1f}s'
    key_times = ';'.join(f'{k:.4f}' for k in times)
    sail = (f'<animateTransform attributeName="transform" type="translate" values="{";".join(f"{x} 0" for x in points)}" '
            f'keyTimes="{key_times}" calcMode="spline" keySplines="{";".join([".45 0 .55 1"] * len(legs))}" '
            f'dur="{dur}" repeatCount="indefinite"/>')
    # Flip to face left on the legs that head left. Discrete values switch at the start of each leg.
    facing = ';'.join('1 1' if b > a else '-1 1' for a, b in legs)
    turn = (f'<animateTransform attributeName="transform" type="scale" values="{facing}" '
            f'keyTimes="{";".join(f"{k:.4f}" for k in times[:-1])}" calcMode="discrete" dur="{dur}" repeatCount="indefinite"/>')
    return (f'<g transform="translate({cx} {by})"><g>{sail}<g>{bob}'
            f'<use href="#boat" fill="{hull}">{turn}</use></g></g></g>')


def boat_routes(grid, count, is_boat):
    """For each boat, the stretch of its row it may sail: tiles that are water with water above and below, so the
    boat never touches a beach, a cliff or anything standing on the land. Boats sharing a stretch split it between
    them, so they never pass through each other."""
    weeks = len(grid)

    def clear(w, d):
        return -1 <= w <= weeks and not (count(w, d) or count(w, d - 1) or count(w, d + 1))

    routes = {}
    for d in range(7):
        row = [w for w in range(weeks) if is_boat(w, d)]
        for w in row:
            lo = hi = w
            while clear(lo - 1, d):
                lo -= 1
            while clear(hi + 1, d):
                hi += 1
            routes[w, d] = [lo, hi]
        for a, b in zip(row, row[1:]):
            if routes[a, d][1] >= b:  # same stretch of water
                mid = (a + b) // 2
                routes[a, d][1] = mid
                routes[b, d][0] = mid + 1
    return routes


def town_board(stats, t, width, top):
    """A wooden sign on two posts in the water, like the notice board in Animal Crossing."""
    title = f'{stats["name"]}\'s island · {stats["total"]:,} contributions this year'
    kinds = [k for k in stats if k not in ('name', 'total')]
    detail = ' · '.join(f'{stats[k]:,} {k}' for k in kinds)
    w = min(width - 2 * S, 600)
    x = (width - w) // 2
    font = 'font-family="\'Trebuchet MS\', \'Segoe UI\', Verdana, sans-serif" text-anchor="middle"'
    posts = ''.join(f'<rect x="{px}" y="{top + 20}" width="5" height="{BOARD - 20}" rx="1.5" fill="{t["wood"]}"/>' for px in (x + 24, x + w - 29))
    return (f'{posts}<rect x="{x}" y="{top + 4}" width="{w}" height="38" rx="10" fill="{t["wood"]}"/>'
            f'<text x="{width // 2}" y="{top + 20}" {font} font-size="12" font-weight="bold" fill="{t["text"]}">{escape(title)}</text>'
            f'<text x="{width // 2}" y="{top + 35}" {font} font-size="10.5" fill="{t["text"]}">{escape(detail)}</text>')


def render(grid, t, stats=None):
    weeks = len(grid)
    width = (weeks + 2) * S
    height = 9 * S + (BOARD if stats else 0)

    def day(w, d):  # None outside the graph
        return grid[w][d] if 0 <= w < weeks and 0 <= d < 7 else None

    def count(w, d):
        return day(w, d) or 0

    def is_boat(w, d):  # boats start on real days with water on all four sides
        return (day(w, d) == 0 and rand(w, d, 4) < .1
                and not any(count(w + a, d + b) for a, b in [(-1, 0), (1, 0), (0, -1), (0, 1)]))

    routes = boat_routes(grid, count, is_boat)
    land, waves, things = '', '', ''
    for d in range(-1, 8):
        for w in range(-1, weeks + 1):
            n = count(w, d)
            x, y = (w + 1) * S, (d + 1) * S
            r = lambda k, w=w, d=d: rand(w, d, k)
            if n:
                corners = [0 if count(w + dw, d) or count(w, d + dd) else 7 for dw, dd in [(-1, -1), (1, -1), (1, 1), (-1, 1)]]
                land += tile(x, y, *corners)
                things += sprite(n, x + S // 2, y + 15, r, t)
            elif (w, d) in routes:
                things += boat(w, d, *routes[w, d], r, t)
            elif not count(w, d + 1) and r(0) < .12:  # no waves right behind land, where they'd peek over roofs
                waves += f'M{x + 5} {y + 10}q2.5-2.5 5 0t5 0'

    board = town_board(stats, t, width, 9 * S) if stats else ''
    # Back to front: sea, waves, shallow water, sandy beach, cliff (the land shifted down), grass, then everything on the land.
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
<defs><path id="land" d="{land}"/><clipPath id="frame"><rect width="{width}" height="{height}" rx="12"/></clipPath>{sprites(t)}</defs>
<g clip-path="url(#frame)">
<rect width="{width}" height="{height}" fill="{t['sea']}"/>
<path d="{waves}" fill="none" stroke="{t['wave']}" stroke-opacity=".7" stroke-width="1.4" stroke-linecap="round"/>
<use href="#land" y="3" fill="{t['shallow']}" stroke="{t['shallow']}" stroke-width="14" stroke-linejoin="round"/>
<g fill="{t['sand']}" stroke="{t['sand']}" stroke-width="6" stroke-linejoin="round"><use href="#land"/><use href="#land" y="4"/></g>
<use href="#land" y="4" fill="{t['cliff']}"/>
<use href="#land" fill="{t['grass']}"/>
{things}
{board}
</g>
</svg>
'''


def main():
    # Command-line arguments, or the action's inputs when GitHub Actions runs this file.
    args = sys.argv[1:]
    user = (args[0] if args else None) or os.environ.get('INPUT_USERNAME')
    out = (args[1] if len(args) > 1 else None) or os.environ.get('INPUT_PATH') or 'village.svg'
    token = os.environ.get('INPUT_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if not user:
        sys.exit(__doc__.strip())

    # --random makes up a graph (GitHub usernames can't start with a hyphen). With a token the API also gives the
    # town board; without one, the public page gives just the graph.
    stats = None
    if user == '--random':
        grid, source = random_grid(), 'a random graph'
        stats = random_stats(grid)
    elif token:
        (grid, stats), source = from_api(user, token), 'the GitHub API'
    else:
        grid, source = from_page(user), 'the public contributions page'

    night_out = re.sub(r'\.svg$', '', out, flags=re.I) + '-dark.svg'
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(render(grid, DAY, stats), encoding='utf-8')
    Path(night_out).write_text(render(grid, NIGHT, stats), encoding='utf-8')
    print(f'Wrote {out} and {night_out} from {source}')


if __name__ == '__main__':
    main()
