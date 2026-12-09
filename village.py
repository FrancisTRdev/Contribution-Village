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
from pathlib import Path

# ---------- Layout ----------

TILE = 20          # tile size in pixels; the map is the contribution grid plus one tile of water on each side
BASE_Y = 15        # how far down a tile its sprite stands
LAND_CORNER = 7    # corner radius of a land tile where it meets water
WAVE_CHANCE = .12  # chance that an open water tile gets a wave
BOAT_CHANCE = .1   # chance that a fully open water day gets a boat

BOAT_SPEED = 8     # pixels per second
BOB_SECONDS = 2.6  # one gentle bob up and down

# The light comes from a low sun just past the top-left corner (not drawn), where the light wash is brightest.
SUN_X, SUN_Y = -6, -6
SEA_GLOW_REACH = 560  # how far the sun's reflection on the sea reaches, in pixels
GLINT_CHANCE = .75    # chance of a glint on open water right next to the sun, fading to 0 ...
GLINT_REACH = 640     # ... this many pixels away
GULLS = 3

# ---------- Palettes ----------
# Flat colors only, no filters: the only soft parts are gradient light (sunrise by day, sunset by night).
# Both palettes have the same list lengths, so tiles pick the same variant in both villages.

DAY = {
    'sea': '#8ad8e8', 'shallow': '#b4ecf2', 'wave': '#ffffff', 'sand': '#f7e8b5', 'cliff': '#c99a64',
    'grass': '#a5dc72', 'tuft': '#6fb34d', 'wood': '#9a6a43', 'wall': '#fff4dc', 'sail': '#ffffff',
    'lit': '#ffd76a', 'unlit': '#9cc3dd', 'shade': '#2c4a3a', 'text': '#fff4dc',
    'flowers': ['#ff8fa3', '#fff27a', '#ffffff'],
    'leaves': ['#5cb85c', '#6cc46a', '#4fa86a'],
    'roofs': ['#f07f6a', '#f7b267', '#e86a8a', '#7fa8e0'],
    'towers': [('#e9eef4', '#7fa8e0'), ('#f6e2c4', '#f07f6a'), ('#dfe9df', '#5cb85c')],  # (wall, roof)
    'wash': [('#fff4c2', .32), ('#ffcf9a', .2), ('#ff9d8a', .08)],  # sunrise: warm gold easing to soft coral
    'sea_glow': ('#fff1b8', .65),         # sky light reflected on the water near the sun
    'glint': '#ffffff',
    'rim': ('#ffffff', .4),               # sunlit edge on walls facing the sun
    'gull': '#4d6b7d',                    # soft slate, so gulls don't read as waves
}
NIGHT = {
    'sea': '#24406a', 'shallow': '#2f5684', 'wave': '#a9c2e6', 'sand': '#8e8467', 'cliff': '#5a4535',
    'grass': '#4c7a48', 'tuft': '#3a6238', 'wood': '#5e4330', 'wall': '#d6c9aa', 'sail': '#dfe5ee',
    'lit': '#ffd76a', 'unlit': '#2e405c', 'shade': '#050a14', 'text': '#f3e6c6',
    'lamp': '#ffc95c',  # only at night: a warm glow under houses and buildings
    'flowers': ['#b5677a', '#c9c06a', '#c9ced6'],
    'leaves': ['#33643f', '#3b7046', '#2f5a3e'],
    'roofs': ['#b05a4c', '#b8834e', '#a54d68', '#566f9c'],
    'towers': [('#66748a', '#566f9c'), ('#857563', '#b05a4c'), ('#5f6f62', '#33643f')],
    'wash': [('#ff9d5c', .3), ('#c4547e', .22), ('#3d2a6b', .22)],  # sunset: amber light fading into violet dusk
    'sea_glow': ('#ff9a5e', .5),
    'glint': '#ffd49a',
    'rim': ('#ff9f5c', .45),
    'gull': '#2a1f3d',                    # silhouettes against the sunset
}


# ---------- Getting the graph ----------
# A graph is a list of weeks, each a list of 7 day counts (None where the week has no such day).

GRAPHQL_QUERY = '''query ($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar { weeks { contributionDays { weekday contributionCount } } }
    }
  }
}'''


def http(url, data=None, headers=None):
    request = urllib.request.Request(url, data=data, headers={'User-Agent': 'contribution-village', **(headers or {})})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode()


def grid_from_api(user, token):
    """The calendar, read via the GraphQL API (covers private contributions too, if the user opted in)."""
    body = json.dumps({'query': GRAPHQL_QUERY, 'variables': {'login': user}}).encode()
    try:
        result = json.loads(http('https://api.github.com/graphql', body, {'Authorization': f'Bearer {token}'}))
    except urllib.error.HTTPError as e:
        sys.exit(f'GitHub API: {e.code} {e.reason}')
    if result.get('errors'):
        sys.exit(f'GitHub API: {result["errors"][0]["message"]}')

    grid = []
    for week in result['data']['user']['contributionsCollection']['contributionCalendar']['weeks']:
        days = [None] * 7  # the first week can start mid-week, so each day is placed by its weekday
        for day in week['contributionDays']:
            days[day['weekday']] = day['contributionCount']
        grid.append(days)
    return grid


def grid_from_page(user):
    """Every day on github.com/users/<user>/contributions has a tooltip like
    for="contribution-day-component-<weekday>-<week>" ...>3 contributions on ..."""
    try:
        html = http(f'https://github.com/users/{urllib.request.quote(user)}/contributions')
    except urllib.error.HTTPError as e:
        sys.exit(f'GitHub returned {e.code} for "{user}"')

    days = re.findall(r'contribution-day-component-(\d+)-(\d+)"[^>]*>(No|[\d,]+) contribution', html)
    if not days:
        sys.exit(f'No contributions found for "{user}"')

    week_count = max(int(week) for _, week, _ in days) + 1
    grid = [[None] * 7 for _ in range(week_count)]
    for weekday, week, amount in days:
        grid[int(week)][int(weekday)] = 0 if amount == 'No' else int(amount.replace(',', ''))
    return grid


def random_grid():
    """A made-up year. How busy each week is drifts from week to week, giving quiet stretches of sea and busy towns."""
    busy = random.random()  # the chance that a day has contributions
    grid = []
    for _ in range(53):
        busy = min(1, max(0, busy + random.random() * 0.8 - 0.4))
        grid.append([1 + int(random.random() ** 3 * 30 * busy) if random.random() < busy else 0 for _ in range(7)])
    return grid


# ---------- Reading the graph ----------

class Calendar:
    """The contribution grid, with lookups that are safe outside its edges."""

    def __init__(self, grid):
        self.grid = grid
        self.weeks = len(grid)

    def day(self, week, weekday):
        """The day's count, or None outside the graph."""
        if 0 <= week < self.weeks and 0 <= weekday < 7:
            return self.grid[week][weekday]
        return None

    def count(self, week, weekday):
        """The day's count, with 0 for missing days and anything outside the graph (both are water)."""
        return self.day(week, weekday) or 0

    def has_boat(self, week, weekday):
        """Boats start on real days with water on all four sides."""
        if self.day(week, weekday) != 0 or noise(week, weekday, 4) >= BOAT_CHANCE:
            return False
        neighbours = [(-1, 0), (1, 0), (0, -1), (0, 1)]
        return not any(self.count(week + dw, weekday + dd) for dw, dd in neighbours)


def noise(week, weekday, key):
    """Deterministic per-tile randomness in [0, 1), so the same graph always gives the same village."""
    s = math.sin(week * 12.9898 + weekday * 78.233 + key * 37.719) * 43758.5453
    return s - math.floor(s)


def pick(options, roll):
    """One of the options, chosen by a roll in [0, 1)."""
    return options[int(roll * len(options))]


def nudge(roll):
    """A small offset of -2 to 2 pixels, to keep things from lining up too neatly on the grid."""
    return round(roll * 4 - 2)


# ---------- Sprite definitions ----------

def sprite_defs(theme):
    """Reusable shapes drawn around their base point (0,0). Parts without a fill take the fill of the <use>."""
    shadow = f'fill="{theme["shade"]}" opacity=".18"'
    grass = (
        '<g id="grass">'
        f'<path d="M-3 0l-1-3.5M0 0v-4.5M3 0l1-3.5" fill="none" stroke="{theme["tuft"]}" '
        'stroke-width="1.4" stroke-linecap="round"/>'
        '</g>'
    )
    rim_color, rim_opacity = theme['rim']
    rim = f'fill="{rim_color}" opacity="{rim_opacity}"'
    # Shadows are long and fall to the right, away from the low sun past the top-left corner.
    tree = (
        '<g id="tree">'
        f'<ellipse cx="3.5" rx="8.5" ry="2.2" {shadow}/>'
        f'<rect x="-1.5" y="-6" width="3" height="6" rx="1" fill="{theme["wood"]}"/>'
        '<circle cy="-11" r="6.5"/>'                                  # crown, takes the leaf color
        '<circle cx="-2.5" cy="-13" r="2.2" fill="#fff" opacity=".3"/>'  # highlight
        '</g>'
    )
    house = (
        '<g id="house">'
        f'<ellipse cx="4" rx="11" ry="2.4" {shadow}/>'
        f'<rect x="-6" y="-8" width="12" height="8" rx="1.5" fill="{theme["wall"]}"/>'
        f'<rect x="-6" y="-7.4" width="1.6" height="7" rx=".8" {rim}/>'                  # sunlit wall edge
        '<path d="M-8.5-7.2Q-9.2-8.2-8.2-9L-1-14.6Q0-15.4 1-14.6L8.2-9Q9.2-8.2 8.5-7.2Z"/>'  # roof
        f'<path d="M-7.4-8.7L-1.2-13.6" fill="none" stroke="{rim_color}" stroke-opacity="{rim_opacity}" '
        'stroke-width="1.1" stroke-linecap="round"/>'                                      # sunlit roof slope
        f'<path d="M-1.6 0v-3.4a1.6 1.6 0 0 1 3.2 0V0z" fill="{theme["wood"]}"/>'          # door
        f'<circle cx="-3.8" cy="-4.2" r="1.3" fill="{theme["lit"]}"/>'
        f'<circle cx="3.8" cy="-4.2" r="1.3" fill="{theme["lit"]}"/>'
        '</g>'
    )
    boat = (
        '<g id="boat">'
        '<path d="M-7-3h14q0 3.5-4 3.5h-6q-4 0-4-3.5z"/>'  # hull
        f'<path d="M0-14v11" stroke="{theme["wood"]}" stroke-width="1.2"/>'  # mast
        f'<path d="M1-13.5v9.5h6z" fill="{theme["sail"]}"/>'
        f'<path d="M-1-10.5v6.5h-4.5z" fill="{theme["sail"]}"/>'
        '</g>'
    )
    return '\n' + '\n'.join([grass, tree, house, boat])


def sun_wash_def(theme):
    """A soft diagonal light wash over the whole scene: sunrise warmth by day, sunset warmth by night.
    Flat color stops only, no blur or filter, so it layers cleanly over the flat art underneath."""
    last = len(theme['wash']) - 1
    stops = ''.join(f'<stop offset="{i * 100 // last}%" stop-color="{color}" stop-opacity="{opacity}"/>'
                    for i, (color, opacity) in enumerate(theme['wash']))
    return f'<linearGradient id="sunWash" x1="0" y1="0" x2="1" y2="1">{stops}</linearGradient>'


def sea_glow_def(theme):
    """The sky's light reflected on the sea: brightest under the sun, fading out across the water."""
    color, opacity = theme['sea_glow']
    return (f'<radialGradient id="seaGlow" cx="{SUN_X}" cy="{SUN_Y}" r="{SEA_GLOW_REACH}" gradientUnits="userSpaceOnUse">'
            f'<stop offset="0" stop-color="{color}" stop-opacity="{opacity}"/>'
            f'<stop offset=".4" stop-color="{color}" stop-opacity="{opacity * .35:.2f}"/>'
            f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></radialGradient>')


# ---------- Sunlight on the water ----------

def glint_chance(x, y):
    """Sparkles on the water crowd together under the sun and thin out further away."""
    distance = math.hypot(x - SUN_X, y - SUN_Y)
    return GLINT_CHANCE * max(0, 1 - distance / GLINT_REACH) ** 2


def draw_glint(x, y, roll):
    """A short streak of sunlight on the water that twinkles on and off."""
    gx, gy = x + 3 + round(roll(8) * 8), y + 5 + round(roll(9) * 10)
    length = 3 + round(roll(10) * 4)
    duration = 2.5 + roll(11) * 2
    return (f'<path d="M{gx} {gy}h{length}" opacity="0">'
            f'<animate attributeName="opacity" values="0;.9;0" dur="{duration:.1f}s" '
            f'begin="-{roll(12) * duration:.2f}s" repeatCount="indefinite"/></path>')


GULL_WINGS = 'M-7-2.5Q-3.5-5 0 0Q3.5-5 7-2.5'  # bent wings meeting at the body


def draw_gulls(width, height, theme):
    """A few gulls gliding across the village towards the sun, flapping now and then, with their shadows below."""
    gulls = ''
    for i in range(GULLS):
        roll = lambda key, i=i: noise(i, 99, key)
        y = round(30 + roll(0) * (height - 75))
        drift = round(6 + roll(1) * 10)
        duration = (width + 80) / (11 + roll(2) * 6)
        flap = 2.2 + roll(3)
        fly = (f'<animateTransform attributeName="transform" type="translate" '
               f'values="{width + 40} {y};{width // 2} {y - drift};-40 {y}" dur="{duration:.1f}s" '
               f'begin="-{roll(4) * duration:.1f}s" repeatCount="indefinite"/>')
        wings = (f'<animateTransform attributeName="transform" type="scale" values="1 1;1 .3;1 1;1 .3;1 1;1 1" '
                 f'keyTimes="0;.1;.2;.3;.4;1" dur="{flap:.1f}s" begin="-{roll(5) * flap:.2f}s" repeatCount="indefinite"/>')
        gulls += (f'<g><path d="{GULL_WINGS}" transform="translate(8 18)" stroke="{theme["shade"]}" stroke-opacity=".15"/>'
                  f'<g><path d="{GULL_WINGS}" stroke="{theme["gull"]}"/>{wings}</g>{fly}</g>')
    return f'<g fill="none" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">{gulls}</g>'


# ---------- Land and what stands on it ----------

def land_tile(x, y, top_left, top_right, bottom_right, bottom_left):
    """A land square. Each corner radius is 0 where it touches more land, so neighbouring tiles merge into islands."""
    right, bottom = x + TILE, y + TILE
    return (f'M{x + top_left} {y}H{right - top_right}Q{right} {y} {right} {y + top_right}'
            f'V{bottom - bottom_right}Q{right} {bottom} {right - bottom_right} {bottom}'
            f'H{x + bottom_left}Q{x} {bottom} {x} {bottom - bottom_left}V{y + top_left}Q{x} {y} {x + top_left} {y}Z')


def land_corners(calendar, week, weekday):
    """Corner radii for a land tile, clockwise from top left. A corner stays square if land is beside or above/below it."""
    corners = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
    return [0 if calendar.count(week + dw, weekday) or calendar.count(week, weekday + dd) else LAND_CORNER
            for dw, dd in corners]


def draw_on_land(count, cx, base_y, roll, theme):
    """What stands on a land tile: grass for 1 contribution, a tree for 2, a house for 3-5, a building for 6+."""
    if count == 1:
        return draw_grass(cx + nudge(roll(1)), base_y + nudge(roll(2)), roll, theme)
    if count == 2:
        x, y = cx + nudge(roll(1)), base_y + nudge(roll(2))
        return f'<use href="#tree" x="{x}" y="{y}" fill="{pick(theme["leaves"], roll(3))}"/>'

    glow = night_glow(cx, base_y, theme)
    if count <= 5:
        return f'{glow}<use href="#house" x="{cx}" y="{base_y}" fill="{pick(theme["roofs"], roll(3))}"/>'
    return glow + draw_building(count, cx, base_y, roll, theme)


def draw_grass(x, y, roll, theme):
    """A tuft of grass, sometimes with a flower beside it."""
    flower = ''
    if roll(4) < .35:
        flower = f'<circle cx="{x + 5}" cy="{y - 2}" r="1.5" fill="{pick(theme["flowers"], roll(5))}"/>'
    return f'<use href="#grass" x="{x}" y="{y}"/>{flower}'


def night_glow(cx, base_y, theme):
    """Window light spilling onto the ground. Only the night palette has a lamp color."""
    if 'lamp' not in theme:
        return ''
    return f'<ellipse cx="{cx}" cy="{base_y}" rx="14" ry="6" fill="{theme["lamp"]}" opacity=".22"/>'


def draw_building(count, cx, base_y, roll, theme):
    """Busier days get taller buildings: 6-7 contributions is 2 floors, 16+ is 5."""
    floors = min(5, count // 4 + 1)
    height = floors * 5 + 2
    wall, roof = pick(theme['towers'], roll(3))

    windows = ''
    for i in range(floors * 3):  # three windows per floor
        column, floor = i % 3, i // 3
        color = theme['lit'] if roll(4 + i) < .6 else theme['unlit']
        windows += (f'<rect x="{column * 4 - 5}" y="{floor * 5 + 2 - height}" width="2" height="3" rx=".6" '
                    f'fill="{color}"/>')

    return (f'<g transform="translate({cx} {base_y})">'
            f'<ellipse cx="4.5" rx="12.5" ry="2.6" fill="{theme["shade"]}" opacity=".18"/>'
            f'<rect x="-7" y="{-height}" width="14" height="{height}" rx="2" fill="{wall}"/>'
            f'<rect x="-7" y="{1 - height}" width="1.8" height="{height - 2}" rx=".9" '
            f'fill="{theme["rim"][0]}" opacity="{theme["rim"][1]}"/>'  # sunlit wall edge
            f'<rect x="-8" y="{-height - 4}" width="16" height="5" rx="2" fill="{roof}"/>'
            f'{windows}</g>')


# ---------- Boats ----------

def boat_routes(calendar):
    """For each boat, the stretch of its row it may sail: tiles that are water with water above and below, so the
    boat never touches a beach, a cliff or anything standing on the land. Boats sharing a stretch split it between
    them, so they never pass through each other. Maps (week, weekday) to [first week, last week]."""

    def open_water(week, weekday):
        return (-1 <= week <= calendar.weeks
                and not (calendar.count(week, weekday)
                         or calendar.count(week, weekday - 1)
                         or calendar.count(week, weekday + 1)))

    routes = {}
    for weekday in range(7):
        boats = [week for week in range(calendar.weeks) if calendar.has_boat(week, weekday)]
        for week in boats:
            first = last = week
            while open_water(first - 1, weekday):
                first -= 1
            while open_water(last + 1, weekday):
                last += 1
            routes[week, weekday] = [first, last]

        for left_boat, right_boat in zip(boats, boats[1:]):
            if routes[left_boat, weekday][1] >= right_boat:  # same stretch of water, so split it down the middle
                middle = (left_boat + right_boat) // 2
                routes[left_boat, weekday][1] = middle
                routes[right_boat, weekday][0] = middle + 1
    return routes


def boat_stops(week, first, last):
    """The x offsets the boat sails through: out to the right end, over to the left end, and back to the start,
    skipping any end it can't move to. Each end stops 3px short of the end tile's centre. The hull is 14px wide,
    so it stays 6px inside the water, clear of the sand (which reaches 3px into neighbouring tiles) and of the
    next boat's stretch of water."""
    right = max(0, (last - week) * TILE - 3)
    left = min(0, (first - week) * TILE + 3)
    stops = [0]
    for x in (right, left, 0):
        if x != stops[-1]:
            stops.append(x)
    return stops


def draw_boat(week, weekday, first, last, roll, theme):
    """A boat that sails back and forth between the weeks first and last of its row, then returns to where it
    started, so the loop is seamless. It eases into each turn and faces the way it's going."""
    cx = (week + 1) * TILE + TILE // 2
    base_y = (weekday + 1) * TILE + BASE_Y + nudge(roll(2))
    hull = pick(theme['roofs'], roll(3))
    bob = (f'<animateTransform attributeName="transform" type="translate" values="0 0;0 -.8;0 0" '
           f'dur="{BOB_SECONDS}s" begin="-{roll(6) * BOB_SECONDS:.2f}s" repeatCount="indefinite"/>')

    stops = boat_stops(week, first, last)
    if len(stops) < 2:  # boxed in, so it just bobs where it is
        return f'<g transform="translate({cx} {base_y})"><g>{bob}<use href="#boat" fill="{hull}"/></g></g>'

    legs = list(zip(stops, stops[1:]))
    distance = sum(abs(end - start) for start, end in legs)
    key_times, travelled = [0], 0
    for start, end in legs:
        travelled += abs(end - start)
        key_times.append(travelled / distance)

    duration = f'{distance / BOAT_SPEED:.1f}s'
    sail = (f'<animateTransform attributeName="transform" type="translate" '
            f'values="{";".join(f"{x} 0" for x in stops)}" '
            f'keyTimes="{format_key_times(key_times)}" '
            f'calcMode="spline" keySplines="{";".join([".45 0 .55 1"] * len(legs))}" '
            f'dur="{duration}" repeatCount="indefinite"/>')

    # Flip to face left on the legs that head left. Discrete values switch at the start of each leg.
    facing = ';'.join('1 1' if end > start else '-1 1' for start, end in legs)
    turn = (f'<animateTransform attributeName="transform" type="scale" values="{facing}" '
            f'keyTimes="{format_key_times(key_times[:-1])}" calcMode="discrete" '
            f'dur="{duration}" repeatCount="indefinite"/>')

    return (f'<g transform="translate({cx} {base_y})"><g>{sail}<g>{bob}'
            f'<use href="#boat" fill="{hull}">{turn}</use></g></g></g>')


def format_key_times(times):
    return ';'.join(f'{t:.4f}' for t in times)


# ---------- The whole scene ----------

def render(grid, theme):
    calendar = Calendar(grid)
    width = (calendar.weeks + 2) * TILE
    height = 9 * TILE
    routes = boat_routes(calendar)

    land, waves, glints, things = [], [], [], []
    for weekday in range(-1, 8):  # row by row, so things further down are drawn in front
        for week in range(-1, calendar.weeks + 1):
            count = calendar.count(week, weekday)
            x, y = (week + 1) * TILE, (weekday + 1) * TILE
            roll = lambda key, week=week, weekday=weekday: noise(week, weekday, key)
            land_below = calendar.count(week, weekday + 1)  # waves and glints right behind land would peek over roofs

            if count:
                land.append(land_tile(x, y, *land_corners(calendar, week, weekday)))
                things.append(draw_on_land(count, x + TILE // 2, y + BASE_Y, roll, theme))
            elif (week, weekday) in routes:
                things.append(draw_boat(week, weekday, *routes[week, weekday], roll, theme))
            elif not land_below and roll(0) < WAVE_CHANCE:
                waves.append(f'M{x + 5} {y + 10}q2.5-2.5 5 0t5 0')
            elif not land_below and roll(7) < glint_chance(x + TILE / 2, y + TILE / 2):
                glints.append(draw_glint(x, y, roll))

    land, waves, glints, things = ''.join(land), ''.join(waves), ''.join(glints), ''.join(things)
    defs = (f'<defs><path id="land" d="{land}"/>'
            f'<clipPath id="frame"><rect width="{width}" height="{height}" rx="12"/></clipPath>'
            f'{sprite_defs(theme)}{sun_wash_def(theme)}{sea_glow_def(theme)}</defs>')

    # Back to front. The island is the same land path drawn several times: shallow water around it, a sandy beach,
    # a cliff (the land shifted down), then the grass on top. Gulls fly over everything, and the sunlight comes last.
    layers = [
        f'<rect width="{width}" height="{height}" fill="{theme["sea"]}"/>',
        f'<rect width="{width}" height="{height}" fill="url(#seaGlow)"/>',  # sunlight reflected on the water
        f'<path d="{waves}" fill="none" stroke="{theme["wave"]}" stroke-opacity=".7" stroke-width="1.4" '
        'stroke-linecap="round"/>',
        f'<g fill="none" stroke="{theme["glint"]}" stroke-width="1.3" stroke-linecap="round">{glints}</g>',
        f'<use href="#land" y="3" fill="{theme["shallow"]}" stroke="{theme["shallow"]}" stroke-width="14" '
        'stroke-linejoin="round"/>',
        f'<g fill="{theme["sand"]}" stroke="{theme["sand"]}" stroke-width="6" stroke-linejoin="round">'
        '<use href="#land"/><use href="#land" y="4"/></g>',
        f'<use href="#land" y="4" fill="{theme["cliff"]}"/>',
        f'<use href="#land" fill="{theme["grass"]}"/>',
        things,
        draw_gulls(width, height, theme),
        f'<rect width="{width}" height="{height}" fill="url(#sunWash)"/>',  # sunrise/sunset light over everything
    ]

    return '\n'.join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        defs,
        '<g clip-path="url(#frame)">',
        *layers,
        '</g>',
        '</svg>',
        '',
    ])


# ---------- Command line and GitHub Action ----------

def read_inputs():
    """Command-line arguments, or the action's inputs when GitHub Actions runs this file."""
    args = sys.argv[1:]
    user = (args[0] if args else None) or os.environ.get('INPUT_USERNAME')
    out = (args[1] if len(args) > 1 else None) or os.environ.get('INPUT_PATH') or 'village.svg'
    token = os.environ.get('INPUT_TOKEN') or os.environ.get('GITHUB_TOKEN')
    return user, out, token


def load_grid(user, token):
    """--random makes up a graph (GitHub usernames can't start with a hyphen). With a token the API also covers
    private contributions (if the user opted in); without one, the public page gives just the public graph.
    Returns the grid and a description of where it came from."""
    if user == '--random':
        return random_grid(), 'a random graph'
    if token:
        return grid_from_api(user, token), 'the GitHub API'
    return grid_from_page(user), 'the public contributions page'


def night_path(out):
    """village.svg -> village-dark.svg"""
    return re.sub(r'\.svg$', '', out, flags=re.I) + '-dark.svg'


def main():
    user, out, token = read_inputs()
    if not user:
        sys.exit(__doc__.strip())

    grid, source = load_grid(user, token)
    night_out = night_path(out)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(render(grid, DAY), encoding='utf-8')
    Path(night_out).write_text(render(grid, NIGHT), encoding='utf-8')
    print(f'Wrote {out} and {night_out} from {source}')


if __name__ == '__main__':
    main()
