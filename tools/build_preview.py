#!/usr/bin/env python3
"""Render content/**/*.md into one self-contained preview page (build/preview.html).

The preview is a single file so it can be shared as one link; the real site will be one HTML file per page.
Markdown subset: headings, paragraphs, nested lists, pipe tables, blockquotes, <details>, emphasis,
[[wiki links]], {{waypoint x, y, z}}, [text](url), ![alt](images/...).
"""
import base64, datetime, glob, gzip, html, json, os, re, shutil, urllib.parse
import yaml
import wikifix, sitefiles

try: YAML_LOADER = yaml.CSafeLoader       # same result as safe_load, several times faster on 400k pages
except AttributeError: YAML_LOADER = yaml.SafeLoader

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
CONTENT = os.environ.get("EQ2_CONTENT", os.path.join(ROOT, "content"))
OUT = os.environ.get("EQ2_OUT", os.path.join(ROOT, "build"))
REDIRECTS = json.load(open(os.path.join(ROOT, "data", "redirects.json"))) if os.path.exists(os.path.join(ROOT, "data", "redirects.json")) else {}
PIN = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-7-6.3-7-11.5A7 7 0 0 1 19 9.5C19 14.7 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.4"/></svg>'
TYPE_LABEL = {"quest": "Quest", "npc": "NPC", "zone": "Zone", "instance": "Instance", "timeline": "Timeline", "lore": "Lore",
              "monster": "Monster", "named": "Named", "poi": "Place", "house": "House", "island": "Island", "page": "Page",
              "item": "Item", "spell": "Spell", "achievement": "Achievement", "disambiguation": "Disambiguation"}
CHUNKS = 100
PLURAL = {"quest": "Quests", "npc": "NPCs", "zone": "Zones", "instance": "Zones", "timeline": "Timelines", "lore": "Lore",
          "monster": "Monsters", "named": "Named monsters", "poi": "Places", "house": "Housing", "island": "Zones", "page": "Pages",
          "item": "Items", "spell": "Spells", "achievement": "Achievements", "disambiguation": "Pages", "guide": "Guides"}
BROWSE = {"quest": "quests", "npc": "npcs", "zone": "zones", "instance": "zones", "timeline": "timelines", "lore": "lore",
          "monster": "monsters", "named": "named", "poi": "pois", "house": "housing", "island": "zones", "page": "pages",
          "item": "items", "spell": "spells", "achievement": "achievements", "disambiguation": "pages", "guide": "guides"}

def fnv(s):
    h = 0x811c9dc5
    for b in s.encode("utf-8"):
        h = ((h ^ b) * 0x01000193) & 0xffffffff
    return h

# ---------------------------------------------------------------- load pages
pages, by_title = {}, {}
for f in sorted(glob.glob(os.path.join(CONTENT, "**", "*.md"), recursive=True)):
    src = open(f, encoding="utf-8").read()
    _, front, body = src.split("---\n", 2)
    fm = yaml.load(front, Loader=YAML_LOADER)
    pid = os.path.relpath(f, CONTENT)[:-3]
    pages[pid] = {"fm": fm, "body": body, "src": src, "path": "content/" + pid + ".md"}
    for t in [fm["title"]] + fm.get("aliases", []):
        by_title.setdefault(t, pid); by_title.setdefault(t.lower(), pid)

def tidy_target(t):
    """Spellings of one title that differ only in encoding: %27, curly apostrophes, underscores, runs of spaces."""
    t = urllib.parse.unquote(t).replace("\u2019", "'").replace("_", " ")
    return re.sub(r"\s+", " ", t).strip()

def resolve(target):
    t = target.split("#")[0].strip()
    if not t: return None, False
    t = t[:1].upper() + t[1:]
    for cand in (t, REDIRECTS.get(t) or "", t.lower(), (REDIRECTS.get(t) or "").lower()):
        if cand and cand in by_title: return by_title[cand], True
    t2 = tidy_target(t)                                # only tried when the plain lookup failed, so it costs nothing on a hit
    if t2 and t2 != t:
        t2 = t2[:1].upper() + t2[1:]
        for cand in (t2, REDIRECTS.get(t2) or "", t2.lower(), (REDIRECTS.get(t2) or "").lower()):
            if cand and cand in by_title: return by_title[cand], True
    return None, REDIRECTS.get(t, "") is not None     # (no page here, exists on the wiki?)

# ---------------------------------------------------------------- inline
def esc(s):
    s = html.escape(s, quote=False)
    s = s.replace("&lt;br&gt;", "<br>")
    return re.sub(r"&amp;(#?\w+);", r"&\1;", s)

def emph(s):
    s = re.sub(r"\*\*\*(.+?)\*\*(.+?)\*(?!\*)", r"<em><strong>\1</strong>\2</em>", s)
    s = re.sub(r"\*\*\*(.+?)\*(.+?)\*\*", r"<strong><em>\1</em>\2</strong>", s)
    s = re.sub(r"\*\*\*(.+?)\*\*\*", r"<strong><em>\1</em></strong>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
    return s

missing_links = {}
def hid(pid):
    return pid.replace("/", ".")

def wikilink(m):
    target, text = m.group(1), m.group(2)
    label = emph(text if text is not None else target)
    pid, on_wiki = resolve(html.unescape(target))
    if pid:
        return '<a href="#%s" data-peek="%s">%s</a>' % (hid(pid), pid, label)
    missing_links[target] = missing_links.get(target, 0) + 1
    if on_wiki:
        return '<span class="pending" title="This page is not on this site yet">%s</span>' % label
    return label

def inline(s):
    s = esc(s)
    if "{{" in s: s = wikifix.fix_inline(s, CUR_TITLE)     # {{!}}, {{PAGENAME}}, {{Coin}}, {{info}} left in older pages
    s = re.sub(r"\{\{waypoint ([-\d.]+), ([-\d.]+), ([-\d.]+)\}\}",
               lambda m: '<button type="button" class="loc" data-loc="/waypoint %s, %s, %s" title="Copy /waypoint">%s%s, %s, %s</button>'
               % (m.group(1), m.group(2), m.group(3), PIN, m.group(1), m.group(2), m.group(3)), s)
    s = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", lambda m: img(m.group(2), m.group(1)), s)
    s = re.sub(r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]", wikilink, s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2" rel="nofollow noopener" target="_blank">\1</a>', s)
    s = re.sub(r"\[([^\]]+)\]\((#[^)]+)\)", r'<a href="\2">\1</a>', s)
    return emph(s)

# Pictures shrunk for the site by tools/web_pictures.py live in images/w/<File_name>.webp (unpacked by the Pages build);
# the icons are images/Item_N.png and images/Spell_N.png. Pages without a matching file show no picture.
PICS = {}
for _d in (os.path.join(ROOT, "images", "w"), os.path.join(OUT, "site", "images", "w")):
    if os.path.isdir(_d): PICS.update({f[:-5].lower(): f for f in os.listdir(_d) if f.endswith(".webp")})
CUR_TITLE = ""          # the page being built, for {{PAGENAME}} left in picture names

def alt_text(src, alt):
    """The caption when the page has one, else a name made from the file name (or the page title). Never empty for a content picture."""
    alt = html.unescape(alt or "").strip()
    if alt: return html.escape(alt)
    name = re.sub(r"\.\w{2,5}$", "", urllib.parse.unquote(src.split("/")[-1])).replace("_", " ").strip()
    if re.fullmatch(r"(?:Item|Spell)[ _]?\d+", name): return html.escape("Icon for " + CUR_TITLE) if CUR_TITLE else "Icon"
    if re.search(r"[A-Za-z]{3,}", name) and not re.fullmatch(r"(?:img|dsc|image|screenshot|file)?[\s\-]*\d+", name, re.I):
        return html.escape(name)
    return html.escape("Picture on the page " + CUR_TITLE) if CUR_TITLE else "Picture"

def img(src, alt, derive=True):
    """<img> for a picture the site has. derive=False keeps alt="" for pure decoration (an icon next to its own name)."""
    alt = alt_text(src, alt) if derive else html.escape(html.unescape(alt or ""))
    if any(os.path.exists(os.path.join(d, src)) for d in (ROOT, os.path.join(OUT, "site"))):
        return '<img src="%s" alt="%s" loading="lazy">' % (src, alt)
    name = re.sub(r"^(?:File|Image):", "", urllib.parse.unquote(src[len("images/"):]).replace(" ", "_"), flags=re.I)
    f = PICS.get(name.replace("{{PAGENAME}}", CUR_TITLE.replace(" ", "_")).lower())
    if f: return '<img src="images/w/%s" alt="%s" loading="lazy">' % (urllib.parse.quote(f), alt)
    return ""

# ---------------------------------------------------------------- blocks
def render_list(lines, steps=False):
    items = []
    for l in lines:
        m = re.match(r"^( *)(- |\d+\. )(.*)$", l)
        if m: items.append([len(m.group(1)), m.group(2) != "- ", m.group(3)])
        elif items: items[-1][2] += " " + l.strip()
    def build(i, indent, top):
        out = []
        while i < len(items) and items[i][0] >= indent:
            ordered = items[i][1]
            cls = ' class="steps"' if (top and steps and ordered) else ""
            out.append("<ol%s>" % cls if ordered else "<ul>")
            while i < len(items) and items[i][0] == indent and items[i][1] == ordered:
                text = inline(items[i][2]); i += 1
                child = ""
                if i < len(items) and items[i][0] > indent:
                    child, i = build(i, items[i][0], False)
                inner = text + child
                out.append("<li>%s</li>" % ("<div>%s</div>" % inner if cls else inner))
            out.append("</ol>" if ordered else "</ul>")
            if i < len(items) and items[i][0] > indent:      # stray deeper item without parent
                child, i = build(i, items[i][0], False); out.append(child)
        return "".join(out), i
    return build(0, items[0][0] if items else 0, True)[0]

def render_table(lines):
    rows = [[c.strip().replace("\\|", "|").replace("\x05", "|") for c in re.split(r"(?<!\\)\|", wikifix.protect_coin_pipes(l.strip()[1:-1]))] for l in lines]
    head, body = rows[0], rows[2:]
    h = "".join("<th>%s</th>" % inline(c) for c in head) if any(head) else ""
    b = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in r) for r in body)
    return '<div class="tablewrap"><table>%s<tbody>%s</tbody></table></div>' % ("<thead><tr>%s</tr></thead>" % h if h else "", b)

def render(md, quest=False):
    lines, out, i, section = md.split("\n"), [], 0, ""
    while i < len(lines):
        l = lines[i]; st = l.strip()
        if not st: i += 1; continue
        m = re.match(r"^(#{1,6}) (.*)$", st)
        if m:
            lvl = min(len(m.group(1)), 4); section = re.sub(r"<[^>]+>", "", inline(m.group(2))).strip().lower()
            out.append("<h%d>%s</h%d>" % (lvl, inline(m.group(2)), lvl)); i += 1; continue
        if st == "---": out.append("<hr>"); i += 1; continue
        if st.startswith("<details>") or st == "</details>" or st.startswith("<summary>"):
            out.append(re.sub(r"<summary>(.*)</summary>", lambda m: "<summary>%s</summary>" % inline(m.group(1)), st)); i += 1; continue
        if st.startswith("|"):
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"): j += 1
            out.append(render_table(lines[i:j])); i = j; continue
        if st.startswith(">"):
            j = i; q = []
            while j < len(lines) and lines[j].strip().startswith(">"):
                q.append(re.sub(r"^\s*> ?", "", lines[j])); j += 1
            out.append("<blockquote>%s</blockquote>" % render("\n".join(q))); i = j; continue
        if re.match(r"^(- |\d+\. )", st):
            j = i
            while j < len(lines) and lines[j].strip() and (re.match(r"^ *(- |\d+\. )", lines[j]) or lines[j].startswith(" ")): j += 1
            out.append(render_list(lines[i:j], steps=quest and section == "steps")); i = j; continue
        j = i; para = []
        while j < len(lines) and lines[j].strip() and not re.match(r"^(#{1,6} |\||>|- |\d+\. |<details|</details)", lines[j].strip()):
            para.append(lines[j].strip()); j += 1
        text = inline(" ".join(para)).strip()
        if text: out.append("<p>%s</p>" % text)
        i = j
    return "\n".join(out)

# ---------------------------------------------------------------- page chrome
FIELDS = {
    "quest": [("level", "Level"), ("difficulty", "Difficulty"), ("zone", "Zone"), ("collection_type", "Collection type"), ("timeline", "Timeline"),
              ("journal_category", "Journal"), ("city_faction", "City faction"), ("repeatable", "Repeatable"),
              ("achievement_xp", "Achievement XP"), ("expansion", "Release"), ("added_in", "Added in"), ("in_game_name", "In-game name")],
    "npc": [("subtitle", "Title"), ("race", "Race"), ("class", "Class"), ("purpose", "Role"), ("zone", "Zone"),
            ("location", "Location"), ("faction", "Faction"), ("added_in", "Added in")],
    "zone": [("release", "Release"), ("levels", "Levels"), ("access", "Access"), ("harvest_tier", "Harvest tier"),
             ("adjacent_zones", "Connects to"), ("dungeons", "Dungeons"), ("instances", "Instances"), ("timelines", "Timelines")],
    "monster": [("in_game_name", "In game"), ("race", "Race"), ("class", "Class"), ("level", "Level"), ("difficulty", "Difficulty"),
                ("group", "Group"), ("zone", "Zone"), ("location", "Location"), ("aggressive", "Aggressive"), ("social", "Social"),
                ("added_in", "Added in")],
    "named": [("in_game_name", "In game"), ("race", "Race"), ("class", "Class"), ("level", "Level"), ("difficulty", "Difficulty"),
              ("zone", "Zone"), ("location", "Location"), ("health", "Health"), ("primary_damage", "Damage"), ("specials", "Specials"),
              ("respawn", "Respawn"), ("placeholder", "Placeholder"), ("drops", "Drops"), ("related_quests", "Quests"),
              ("achievement_xp", "Achievement XP"), ("aggressive", "Aggressive"), ("added_in", "Added in")],
    "poi": [("zone", "Zone"), ("location", "Location"), ("discovery_xp", "Discovery XP"), ("achievement", "Achievement"), ("added_in", "Added in")],
    "instance": [("release", "Release"), ("levels", "Levels"), ("access", "Type"), ("difficulty", "Difficulty"), ("players", "Players"),
                 ("entered_from", "Entered from"), ("entrance", "Entrance"), ("access_quest", "Access quest"),
                 ("related_quest", "Related quest"), ("success_lockout", "Lockout"), ("failure_lockout", "Failure lockout")],
    "house": [("city", "City"), ("zone", "Zone"), ("street", "Street"), ("location", "Location"), ("price", "Price"),
              ("upkeep", "Upkeep"), ("rooms", "Rooms"), ("item_slots", "Item slots"), ("guild_level", "Guild level")],
    "item": [("item_kind", "Kind"), ("item_subtype", "Type"), ("tier", "Tier"), ("level", "Level"), ("item_level", "Item level"),
             ("slot", "Slot"), ("classes", "Classes"), ("flags", "Flags"), ("description", "Description"), ("stats", "Stats"),
             ("effect_name", "Effect"), ("effects", "Effects"), ("contains", "Contains"), ("recipes", "Recipes"), ("creates", "Creates"),
             ("obtained_from", "Obtained from"), ("expansion", "Release"), ("used_in_quest", "Used in quest"), ("starts_quest", "Starts quest"),
             ("item_link", "Item link")],
    "spell": [("class", "Class"), ("spell_type", "Type"), ("category", "Category"), ("levels", "Level"), ("target", "Target"),
              ("power_cost", "Power"), ("health_cost", "Health"), ("concentration", "Concentration"), ("cast_time", "Cast time"),
              ("recast", "Recast"), ("duration", "Duration"), ("range", "Range"), ("radius", "Radius"), ("max_targets", "Max targets"),
              ("mastery", "Mastery"), ("description", "Description"), ("effects", "Effects")],
    "achievement": [("in_game_name", "In game"), ("description", "Description"), ("category", "Category"), ("subcategory", "Subcategory"),
                    ("points", "Points"), ("requirements", "Requirements"), ("quota", "Quota"), ("rewards", "Rewards"), ("hidden", "Hidden")],
    "disambiguation": [],
    "timeline": [("zone", "Zone"), ("levels", "Levels"), ("difficulty", "Difficulty"),
                 ("previous_timeline", "Previous"), ("next_timeline", "Next"), ("side_timelines", "Side timelines")],
}

STAT = {"str": "STR", "sta": "STA", "agi": "AGI", "wis": "WIS", "int": "INT", "mit": "Mitigation", "dtype": "Armor type",
        "health": "Health", "power": "Power", "crit": "Crit chance", "critbonus": "Crit bonus", "potency": "Potency",
        "resolve": "Resolve", "multi": "Multi attack", "dps": "DPS mod", "haste": "Haste", "fervor": "Fervor",
        "ability": "Ability mod", "reuse": "Reuse speed", "casting": "Casting speed", "recovery": "Recovery speed",
        "block": "Block", "dmg": "Damage", "delay": "Delay", "rating": "Rating", "range": "Range", "wtype": "Weapon type"}
def fval(v, kind=None):
    if v is True: return "Yes"
    if isinstance(v, dict):
        return '<table class="stats">%s</table>' % "".join("<tr><th>%s</th><td>%s</td></tr>" % (
            html.escape(STAT.get(k, k.replace("_", " ").capitalize())), inline(str(x))) for k, x in v.items())
    if isinstance(v, str) and "\n" in v.strip(): return render(v)
    if isinstance(v, str) and v.startswith("\\aITEM"): return '<code class="itemlink">%s</code>' % html.escape(v)
    if isinstance(v, list): return "<br>".join(inline(str(x)) for x in v)
    return inline(str(v))

def plain(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", inline(str(s))))).strip()

IN_ZONE = {}
PINS = {}                  # zone pid -> [(x, y, z, kind, pid)] from pages that name exactly one zone
WAYPOINT = re.compile(r"\{\{waypoint ([-\d.]+), ([-\d.]+), ([-\d.]+)\}\}")
PIN_FIELD = {"npc": "location", "monster": "location", "named": "location", "poi": "location", "house": "location", "quest": "starts"}
def index_zones():
    for pid, p in pages.items():
        z = p["fm"].get("zone")
        if not isinstance(z, str): continue
        zps = []
        for m in re.finditer(r"\[\[([^\]|]+)", z):
            zp, _ = resolve(m.group(1))
            if zp and zp != pid: IN_ZONE.setdefault(zp, []).append(pid); zps.append(zp)
        kind = p["fm"]["type"]
        if len(set(zps)) != 1 or kind not in PIN_FIELD or not isinstance(p["fm"].get(PIN_FIELD[kind]), str): continue
        seen = set()
        for m in WAYPOINT.finditer(p["fm"][PIN_FIELD[kind]]):
            x, y, zz = (float(v) for v in m.groups())
            if (x, zz) in seen: continue
            seen.add((x, zz)); PINS.setdefault(zps[0], []).append((x, y, zz, kind, pid))

# Waypoint map: in EQ2 north is -z and east is -x, so the map draws -x to the right and z downwards.
PIN_KINDS = [("quest", "Quest starts"), ("npc", "NPCs"), ("named", "Named"), ("monster", "Monsters"), ("poi", "Places"), ("house", "Housing")]
def nice_step(span):
    for s in (10, 25, 50, 100, 250, 500, 1000, 2500, 5000):
        if span / s <= 8: return s
    return 10000

def fmt(v):
    return ("%d" % v) if v == int(v) else ("%g" % v)

def zone_map(pid):
    pins = PINS.get(pid, [])
    if len(pins) < 2: return ""
    xs, zs = sorted(-p[0] for p in pins), sorted(p[2] for p in pins)
    def bounds(v):                       # a few mistyped waypoints would squash the rest into a corner
        q = lambda f: v[min(len(v) - 1, int(f * (len(v) - 1) + .5))]
        lo, hi = (q(.02), q(.98)) if len(v) >= 20 else (v[0], v[-1])
        pad = max((hi - lo) * .35, 40)
        return max(v[0], lo - pad), min(v[-1], hi + pad)
    x0, x1 = bounds(xs); z0, z1 = bounds(zs)
    edge = max(x1 - x0, z1 - z0, 100) * .04                            # room for the pins and axis labels at the edges
    x0, x1, z0, z1 = x0 - edge, x1 + edge, z0 - edge, z1 + edge
    w, h = x1 - x0, z1 - z0
    if w < h * .6: c = (x0 + x1) / 2; w = h * .6; x0, x1 = c - w / 2, c + w / 2
    if h < w * .6: c = (z0 + z1) / 2; h = w * .6; z0, z1 = c - h / 2, c + h / 2
    step = nice_step(max(w, h)); r = max(w, h) / 110
    grid = []
    for v in range(int(x0 // step + 1) * step, int(x1) + 1, step):
        grid.append('<line x1="%s" y1="%s" x2="%s" y2="%s"/><text x="%s" y="%s">%s</text>' % (v, z0, v, z1, v + r * .6, z1 - r * .8, fmt(-v)))
    for v in range(int(z0 // step + 1) * step, int(z1) + 1, step):
        grid.append('<line x1="%s" y1="%s" x2="%s" y2="%s"/><text x="%s" y="%s">%s</text>' % (x0, v, x1, v, x0 + r * .6, v - r * .6, fmt(v)))
    order = {k: i for i, (k, _) in enumerate(PIN_KINDS)}
    shown, off = [], 0
    for x, y, z, kind, q in sorted(pins, key=lambda p: -order[p[3]]):      # quest starts drawn last, on top
        if not (x0 <= -x <= x1 and z0 <= z <= z1): off += 1; continue
        loc = "/waypoint %s, %s, %s" % (fmt(x), fmt(y), fmt(z))
        shown.append('<circle class="wpin" data-k="%s" data-peek="%s" data-loc="%s" cx="%.1f" cy="%.1f" r="%.1f" tabindex="0" role="button" aria-label="%s, %s"/>'
                     % (kind, q, loc, -x, z, r, html.escape(pages[q]["fm"]["title"]), loc))
    kinds = [(k, l, sum(1 for p in pins if p[3] == k)) for k, l in PIN_KINDS]
    legend = "".join('<button type="button" class="wpkey" data-k="%s" aria-pressed="true"><i></i>%s <span class="count">%d</span></button>' % (k, l, n)
                     for k, l, n in kinds if n)
    rows = "".join('<tr data-k="%s"><td><a href="#%s" data-peek="%s">%s</a></td><td>%s</td><td>%s</td></tr>' % (
        kind, hid(q), q, html.escape(pages[q]["fm"]["title"]), TYPE_LABEL.get(kind, ""), inline("{{waypoint %s, %s, %s}}" % (fmt(x), fmt(y), fmt(z))))
        for x, y, z, kind, q in sorted(pins, key=lambda p: pages[p[4]]["fm"]["title"].lower()))
    note = "Click a pin to copy its /waypoint, or hover it to see what is there. Scroll or use the buttons to zoom, and drag to move."
    if off: note += " %d waypoint%s far from the rest %s left off the map but %s in the list below." % (off, "s" if off > 1 else "", "are" if off > 1 else "is", "are" if off > 1 else "is")
    return ('<h2>Waypoint map</h2><div class="wpmap"><div class="wpbar">%s<span class="wpzoom"><button type="button" data-z="1.5" aria-label="Zoom in">+</button>'
            '<button type="button" data-z="0.667" aria-label="Zoom out">−</button><button type="button" data-z="0" aria-label="Reset zoom">Reset</button></span></div>'
            '<svg viewBox="%.1f %.1f %.1f %.1f" data-vb="%.1f %.1f %.1f %.1f" data-r="%.2f" role="img" aria-label="Waypoints in %s. North is up.">'
            '<g class="wpgrid" style="stroke-width:%.2f;font-size:%.1fpx">%s</g><g>%s</g><text class="wpnorth" x="%.1f" y="%.1f" style="font-size:%.1fpx">N ↑</text></svg>'
            '<p class="derived">%s Pins come from the location of each NPC, monster, place and quest start that names this zone.</p>'
            '<details><summary>Every waypoint <span class="count">%d</span></summary><div class="tablewrap"><table class="wplist"><thead><tr><th>Name</th><th>Type</th><th>Waypoint</th></tr></thead>'
            '<tbody>%s</tbody></table></div></details></div>') % (
        legend, x0, z0, w, h, x0, z0, w, h, r, html.escape(pages[pid]["fm"]["title"]), r * .15, r * 2.2, "".join(grid), "".join(shown),
        x1 - r * 6, z0 + r * 3.2, r * 2.6, note, len(pins), rows)

GROUPS = [("quest", "Quests that start here"), ("npc", "NPCs"), ("named", "Named monsters"), ("monster", "Monsters"),
          ("poi", "Places"), ("house", "Housing"), ("instance", "Instances")]
def zone_section(pid):
    kids = IN_ZONE.get(pid, [])
    if not kids: return ""
    out = ['<h2>In this zone</h2><p class="derived">Gathered from every page that names this zone.</p>']
    for kind, label in GROUPS:
        ps = sorted((k for k in kids if pages[k]["fm"]["type"] == kind), key=lambda k: pages[k]["fm"]["title"].lower())
        if not ps: continue
        out.append('<details%s><summary>%s <span class="count">%d</span></summary><ul class="npcgrid">%s</ul></details>' % (
            " open" if kind == "quest" else "", label, len(ps),
            "".join('<li><a href="#%s" data-peek="%s">%s</a></li>' % (hid(k), k, html.escape(pages[k]["fm"]["title"])) for k in ps)))
    return "".join(out)

def piece_rows(pieces):
    """Collection pieces as [name, icon, page id, note]; the name is the key progress is saved under."""
    out = []
    for pc in pieces:
        if not isinstance(pc, dict) or not pc.get("name"): continue
        ppid = resolve(pc.get("page") or pc["name"])[0]
        icon = pc.get("icon", "")
        out.append([str(pc["name"]), icon if icon and img(icon, "", derive=False) else "", ppid or "", pc.get("note", "")])
    return out

def collection_section(pid, pieces):
    """Checklist of a collection's pieces; the template restores and saves the ticks (localStorage)."""
    rows = piece_rows(pieces)
    if not rows: return ""
    items = "".join('<li><label><input type="checkbox" data-piece="%s">%s<span>%s</span></label>%s</li>' % (
        html.escape(n), '<img src="%s" alt="" loading="lazy">' % html.escape(ic) if ic else "",
        '<a href="#%s" data-peek="%s">%s</a>' % (hid(pp), pp, html.escape(n)) if pp else html.escape(n),
        ' <small>%s</small>' % inline(note) if note else "") for n, ic, pp, note in rows)
    return ('<section class="coll" data-coll="%s"><h2>Pieces <span class="count" data-coll-count>0 / %d</span></h2>'
            '<p class="derived">Tick the pieces you have found. Your progress is saved in this browser and shows in the '
            '<a href="#collections">collections tracker</a>.</p><ul class="pieces">%s</ul></section>') % (html.escape(pid), len(rows), items)

def build_page(pid, p):
    global CUR_TITLE
    fm, kind = p["fm"], p["fm"]["type"]
    CUR_TITLE = fm["title"]
    rows = []
    for k, label in FIELDS.get(kind, [(k, k.replace("_", " ").capitalize()) for k in fm if k not in
                                      ("title", "type", "aliases", "categories", "source", "image", "image_caption")]):
        if k in fm and k != "starts": rows.append("<dt>%s</dt><dd>%s</dd>" % (label, fval(fm[k])))
    if kind == "item" and not fm.get("expansion"): rows.append("<dt>Release</dt><dd>Release unknown</dd>")
    if fm.get("expansion_source") == "level":
        rows = [r.replace("<dt>Release</dt><dd>%s</dd>" % fval(fm["expansion"]),
                          "<dt>Release</dt><dd>%s <small>(estimated from its level)</small></dd>" % fval(fm["expansion"])) for r in rows]
    icon = img(fm["icon"], "") if fm.get("icon") else ""      # alt: "Icon for <title>"
    pic = img(fm["image"], html.escape(fm["title"])) if isinstance(fm.get("image"), str) else ""
    if pic and fm.get("image_caption"): pic += "<figcaption>%s</figcaption>" % inline(str(fm["image_caption"]))
    pic = '<figure class="boxpic">%s</figure>' % pic if pic else ""
    box = '<aside class="infobox"><header>%s%s</header>%s<dl>%s</dl></aside>' % (icon, TYPE_LABEL.get(kind, "Page"), pic, "".join(rows)) if rows or pic else ""
    top = []
    if fm.get("removed_from_game"):
        note = fm["removed_from_game"]
        top.append('<p class="callout red"><strong>Removed from the game.</strong> %s</p>' % ("" if note is True else inline(note)))
    if fm.get("events"):
        top.append('<p class="tags">%s</p>' % " ".join(('<a class="tag green" href="#ev.%s">%s</a>' % (slug(e), html.escape(e)))
                                                       if e in EV_NAMES else '<span class="tag green">%s</span>' % html.escape(e) for e in fm["events"]))
    if kind == "quest":
        chain = []
        if fm.get("prerequisite"): chain.append('<div><small>Comes after</small>%s</div>' % inline(fm["prerequisite"]))
        chain.append('<strong><small>This quest</small>%s</strong>' % html.escape(fm["title"]))
        if fm.get("next_quest"): chain.append('<div><small>Leads to</small>%s</div>' % inline(fm["next_quest"]))
        if len(chain) > 1: top.append('<div class="chain">%s</div>' % "".join(chain))
        if fm.get("starts"): top.append('<p class="starts"><span class="tag red">Start</span> %s</p>' % inline(fm["starts"]))
    body = render(wikifix.fix_block(p["body"]), quest=(kind == "quest"))
    if kind == "quest" and fm.get("pieces"): top.append(collection_section(pid, fm["pieces"]))
    s = fm.get("source")     # forum guides carry their own credit line in the body
    credit = "" if not s else ('<p class="credit">Adapted from <a href="%s" rel="nofollow noopener" target="_blank">%s</a> on the EverQuest II Wiki (Fandom), '
              'revision %s of %s, by <a href="%s" rel="nofollow noopener" target="_blank">its contributors</a>. '
              'Licensed <a href="https://creativecommons.org/licenses/by-sa/3.0/" rel="noopener" target="_blank">CC BY-SA 3.0</a>.</p>'
              % (s["url"], html.escape(s["title"]), s["revision"], s["revised"][:10], s["history"]))
    crumb = '<a href="#home">Home</a> › %s' % (inline(fm["zone"]) + " › " if fm.get("zone") and kind != "zone" else "") + ('<a href="#browse.%s">%s</a>' % (BROWSE[kind], PLURAL[kind]) if kind in BROWSE else PLURAL.get(kind, "Pages"))
    main = "\n".join(top) + "\n" + body + ((zone_map(pid) + zone_section(pid)) if kind in ("zone", "instance", "island") else "")
    html_ = ('<div class="crumbs">%s</div><div class="art-head"><h1>%s</h1><button type="button" class="editbtn" data-edit="%s">Edit this page</button></div>'
             '<div class="%s"><div class="article">%s</div>%s</div>%s') % (
        crumb, html.escape(fm["title"]), pid, ("with-box" if main.strip() else "box-only") if box else "", main, box, credit)
    peek = TYPE_LABEL.get(kind, "Page")
    bits = []
    if kind == "quest":
        bits = [("Level " + str(fm["level"])) if fm.get("level") else "", fm.get("difficulty", ""), plain(fm.get("zone", ""))]
        summary = plain(fm.get("starts", ""))
    elif kind == "item":
        bits = [str(fm.get("item_kind", "")), str(fm.get("tier", "")), ("Level " + str(fm["level"])) if fm.get("level") else "", str(fm.get("slot", ""))]
        summary = plain(fm.get("description", "") or fm.get("obtained_from", ""))
    elif kind == "spell":
        bits = [plain(fm.get("class", "")), ("Level " + str(fm["levels"]).split(",")[0]) if fm.get("levels") else "", str(fm.get("category", ""))]
        summary = plain(fm.get("description", ""))
    elif kind == "achievement":
        bits = [str(fm.get("category", "")), str(fm.get("subcategory", "")), ("%s points" % fm["points"]) if fm.get("points") else ""]
        summary = plain(fm.get("description", ""))
    elif kind in ("npc", "monster", "named", "poi", "house"):
        bits = [("Level " + str(fm["level"])) if fm.get("level") else "", str(fm.get("difficulty", "")), str(fm.get("race", "")), plain(fm.get("zone", ""))]
        summary = plain(fm.get("location", ""))
    else:
        bits = [("Levels " + str(fm["levels"])) if fm.get("levels") else ""]
        m = re.search(r"^[^#|>\-!\n][^\n]{20,}", p["body"], re.M); summary = plain(m.group(0))[:200] if m else ""
    return html_, {"t": fm["title"], "k": peek, "m": " · ".join(b for b in bits if b), "s": summary[:220],
                   "a": fm.get("aliases", []), "lvl": str(fm.get("level", fm.get("levels", ""))), "d": str(fm.get("difficulty", fm.get("access", ""))),
                   "z": plain(fm.get("zone", "")) if kind != "zone" else "", "x": fm.get("expansion", ""),
                   "xe": 1 if fm.get("expansion_source") == "level" else 0}

# Classic weapon questlines players look for by name; shown with the signature questlines of their release.
FEATURED = {"Claymore Timeline": "The Claymore", "Swords of Destiny Timeline": "Swords of Destiny: Soulfire",
            "Prismatic Weapon Timeline": "Prismatic weapon", "Peacock Club Timeline": "Peacock Club: Prismatic 2.0"}

def questlines():
    """Per release: signature questlines, epic weapon quests (by class), heritage quests and timelines, in play order."""
    out = {}
    def title_of(v):
        m = re.search(r"\[\[([^\]|]+)", str(v or "")); return m.group(1).strip() if m else str(v or "").strip()
    def order(pids):
        by_t = {pages[p]["fm"]["title"]: p for p in pids}
        nxt, has_prev = {}, set()
        for p in pids:
            n = resolve(title_of(pages[p]["fm"].get("next_quest")))[0]
            if n in pids: nxt[p] = n; has_prev.add(n)
            pr = resolve(title_of(pages[p]["fm"].get("prerequisite")))[0]
            if pr in pids: has_prev.add(p); nxt.setdefault(pr, p)
        lvl = lambda p: (float((re.search(r"\d+(?:\.\d+)?", str(pages[p]["fm"].get("level", ""))) or re.search(r"\d+", "999")).group()), pages[p]["fm"]["title"])
        seq, seen = [], set()
        for start in sorted((p for p in pids if p not in has_prev), key=lvl) + sorted(pids, key=lvl):
            p = start
            while p and p not in seen:
                seen.add(p); seq.append(p); p = nxt.get(p)
        return seq
    groups = {}
    featured = {}                            # quest pid -> featured timeline title
    for tl in FEATURED:
        tp = resolve(tl)[0]
        if not tp: continue
        for m in re.finditer(r"\[\[([^\]|#]+)", pages[tp]["body"]):
            q = resolve(m.group(1).strip())[0]
            if q and pages[q]["fm"]["type"] == "quest": featured.setdefault(q, tl)
    for pid, p in pages.items():
        tl = title_of(p["fm"].get("timeline"))
        if p["fm"]["type"] == "quest" and tl in FEATURED: featured[pid] = tl
        fm = p["fm"]; x = fm.get("expansion"); cats = fm.get("categories", [])
        if not x: continue
        if fm["type"] == "timeline":
            groups.setdefault((x, "tl", "Timelines"), []).append(pid); continue
        if fm["type"] != "quest": continue
        epic = [c for c in cats if "Epic Weapon" in c]
        if epic:
            cls = next((re.match(r"(.+?) Epic Weapon Quests", c).group(1) for c in epic if re.match(r".+? Epic Weapon Quests", c)), "")
            if "Epic Weapon 2.0 Quests" in cats: cls = "Epic 2.0" + (": " + cls if cls else "")
            groups.setdefault((x, "epic", cls or "All classes"), []).append(pid)
        elif pid in featured:
            groups.setdefault((x, "sig", FEATURED[featured[pid]]), []).append(pid)
        elif "Signature Quests" in cats:
            name = plain(fm.get("timeline", ""))
            if name.lower() in ("", "signature quest timeline", "signature quests timeline"): name = "Other signature quests"
            groups.setdefault((x, "sig", name), []).append(pid)
        if "Heritage Quests" in cats:
            groups.setdefault((x, "her", "Heritage quests"), []).append(pid)
    for (x, kind, name), pids in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2].startswith(("Other", "All")), kv[0][2])):
        out.setdefault(x, {}).setdefault(kind, []).append([name, order(pids) if kind in ("sig", "epic") else
                                                          sorted(pids, key=lambda p: pages[p]["fm"]["title"])])
    return out

# ---------------------------------------------------------------- gear finder
# Equipment and adornments with slot, level, tier, classes, type and numeric stats, one file per slot (data/g/<n>),
# so the gear finder loads only the slots it filters on. Classes come from the "<Class> Equipment/Adornments" categories.
CLASSES = ["Guardian", "Berserker", "Monk", "Bruiser", "Shadowknight", "Paladin", "Templar", "Inquisitor", "Warden", "Fury",
           "Mystic", "Defiler", "Channeler", "Wizard", "Warlock", "Illusionist", "Coercer", "Conjuror", "Necromancer",
           "Troubador", "Dirge", "Swashbuckler", "Brigand", "Ranger", "Assassin", "Beastlord"]
GEAR_KINDS = {"Equipment": "Equipment", "Adornment": "Adornments"}
def gear_num(v):
    m = re.match(r"^\s*\+?(-?[\d,]*\.?\d+)\s*%?\s*$", str(v))
    if not m: return None
    n = float(m.group(1).replace(",", ""))
    return int(n) if n == int(n) else round(n, 2)

def gear_index():
    """{slot: [[slug, title, icon, level, tier, classmask, release, type, {stat: number}, kind]]} plus string tables."""
    bit = {c: 1 << i for i, c in enumerate(CLASSES)}
    shards, tiers, types, stat_count = {}, [], [], {}
    def ix(table, v):
        if v not in table: table.append(v)
        return table.index(v)
    for pid, p in pages.items():
        fm = p["fm"]
        if fm.get("type") != "item" or fm.get("item_kind") not in GEAR_KINDS: continue
        kind = fm["item_kind"]
        slot = re.sub(r"\s+", " ", plain(fm.get("slot") or "")).strip()
        slot = (slot.capitalize() + " slot") if kind == "Adornment" and slot else slot.title() or "Unknown slot"
        m = re.search(r"\d+", str(fm.get("level") or ""))
        mask = 0
        for c in fm.get("categories") or []:
            n = re.match(r"(.+?) (?:Equipment|Adornments)$", c)
            if n and n.group(1) in bit: mask |= bit[n.group(1)]
        st = fm.get("stats") if isinstance(fm.get("stats"), dict) else {}
        nums = {}
        for k, v in st.items():
            n = gear_num(v)
            if n is not None and k not in ("delay", "charges", "recast", "duration", "damage"): nums[k] = n; stat_count[k] = stat_count.get(k, 0) + 1
        ty = plain(st.get("dtype") or st.get("wtype") or fm.get("item_subtype") or "")
        icon = re.search(r"Item_(\d+)\.png", str(fm.get("icon") or ""))
        shards.setdefault((kind, slot), []).append(
            [pid.split("/", 1)[1], fm["title"], int(icon.group(1)) if icon else 0, int(m.group()) if m else 0,
             ix(tiers, str(fm.get("tier") or "")), mask, fm.get("expansion") or "", ix(types, ty), nums,
             1 if fm.get("expansion_source") == "level" else 0])
    return shards, tiers, types, stat_count

# Live (holiday) events in calendar order: name, main page, the real-world holiday it matches, dates
# (month, day, month, day, year: the latest official dates, and the year they are for;
# 0 = every month), and the category names that mark its content. Pages also join an event through their `events:`
# front matter. The 2027 runs are from Kaitheel's December 2, 2026 forum calendar. Frostfell keeps the
# December 2, 2026–January 4, 2027 run, which is on now. Update the dates when the next announcement lands.
EVENTS = [
    ("Erollisi Day", "Erollisi Day", "Valentine's Day", (2, 4, 2, 17, 2027), ["Erollisi Day"]),
    ("Chronoportal Phenomenon", "Chronoportal Phenomenon", "EverQuest anniversary", (3, 4, 3, 18, 2027), ["Chronoportal Phenomenon", "Chronoportals"]),
    ("Brew Day", "Brew Day", "St. Patrick's Day", (3, 11, 3, 24, 2027), ["Brew Day"]),
    ("Beast'r Eggstravaganza", "Beast'r Eggstravaganza", "Spring and Easter", (3, 25, 3, 31, 2027), ["Beast'r Eggstravaganza", "Beast'r"]),
    ("Bristlebane Day", "Bristlebane Day", "April Fools' Day", (4, 1, 4, 15, 2027), ["Bristlebane Day"]),
    ("Tinkerfest", "Tinkerfest", "", (6, 10, 6, 24, 2027), ["Tinkerfest"]),
    ("Summer Jubilee", "Summer Jubilee", "Summer", (6, 10, 8, 19, 2027), ["Summer Jubilee"]),
    ("Scorched Sky Celebration", "Scorched Sky", "Summer fireworks", (7, 1, 7, 14, 2027), ["Scorched Sky"]),
    ("Oceansfull Festival", "Oceansfull Festival", "", (8, 5, 8, 19, 2027), ["Oceansfull Festival", "Oceansfull"]),
    ("Nights of the Dead", "Nights of the Dead", "Halloween", (10, 8, 11, 1, 2027), ["Nights of the Dead"]),
    ("Heroes' Festival", "Heroes' Festival Timeline", "EverQuest II's birthday", (11, 4, 11, 17, 2027), ["Heroes' Festival", "Heroes Festival"]),
    ("Frostfell", "Frostfell", "Winter holidays", (12, 2, 1, 4, 2026), ["Frostfell"]),
    ("City Festival", "City Festival", "Monthly", (0, 1, 0, 7), ["City Festival"]),
    ("Moonlight Enchantments", "Moonlight Enchantments", "Monthly", (0, 20, 0, 21), ["Moonlight Enchantments"]),
    ("Year of Darkpaw", "Year of Darkpaw Timeline", "2024 only", None, ["Year of Darkpaw"]),
]
EV_NAMES = {e[0] for e in EVENTS}
EV_GROUPS = [("quests", "Quests", ("quest", "timeline")), ("npcs", "Vendors and NPCs", ("npc",)),
             ("items", "Rewards and items", ("item",)), ("achievements", "Achievements", ("achievement",)),
             ("zones", "Zones and instances", ("zone", "instance", "poi")), ("monsters", "Monsters", ("named", "monster")),
             ("more", "More pages", ("page", "spell", "lore", "guide", "house", "disambiguation"))]

def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower().replace("'", "")).strip("-")

def events():
    """Per live event: its dates, a summary from its main page, and every page tagged with it, grouped for the event page."""
    out = []
    for name, main_title, real, when, cats in EVENTS:
        mine = []
        for pid, p in pages.items():
            fm = p["fm"]
            if name in (fm.get("events") or []) or any(c == k or c.startswith(k + " ") for c in fm.get("categories", []) for k in cats):
                mine.append(pid)
        main_pid = resolve(main_title)[0]
        # Quests the event's guide or timeline links to belong to it too; not every one carries the event category.
        for guide in {main_pid, resolve(name + " Timeline")[0]} - {None}:
            for t in re.findall(r"\[\[([^\]|#]+)", pages[guide]["body"]):
                q = resolve(t.strip())[0]
                if q and q not in mine and pages[q]["fm"]["type"] == "quest": mine.append(q)
        summary, credit = "", None
        if main_pid:
            mp = pages[main_pid]
            m = re.search(r"^[^#|>\-!<\n*][^\n]{60,}", mp["body"], re.M)
            summary = inline(m.group(0).strip()) if m else ""
            credit = mp["fm"].get("source")
        groups = {}
        for pid in mine:
            if pid == main_pid: continue
            fm = pages[pid]["fm"]; kind = fm["type"]
            g = next((k for k, _, kinds in EV_GROUPS if kind in kinds), "more")
            if g == "quests":
                row = [pid, fm["title"], str(fm.get("level", fm.get("levels", ""))), inline(fm["starts"]) if fm.get("starts") else "",
                       "Timeline" if kind == "timeline" else ""]
            elif g in ("npcs", "monsters"):
                row = [pid, fm["title"], plain(fm.get("zone", "")), inline(str(fm["location"])) if fm.get("location") else "",
                       str(fm.get("subtitle", fm.get("level", "")))]
            elif g == "items":
                row = [pid, fm["title"], " ".join(str(fm.get(k, "")) for k in ("item_kind", "item_subtype") if fm.get(k)).strip(),
                       plain(fm.get("obtained_from", ""))[:120]]
            elif g == "achievements":
                row = [pid, fm["title"], plain(fm.get("description", ""))[:160], str(fm.get("points", ""))]
            else:
                row = [pid, fm["title"], TYPE_LABEL.get(kind, "Page"), plain(fm.get("zone", "")) if kind != "zone" else ""]
            groups.setdefault(g, []).append(row)
        def lvl(r):
            m = re.search(r"\d+", r[2]); return (0, int(m.group())) if m else (1, 0)
        for g, rows in groups.items():
            rows.sort(key=lambda r: lvl(r) + (r[1].lower(),) if g == "quests" else (r[1].lower(),))
        out.append({"n": name, "s": slug(name), "real": real, "when": list(when) if when else None, "main": main_pid,
                    "sum": summary, "src": credit and {"url": credit["url"], "title": credit["title"], "history": credit["history"]},
                    "g": groups})
    return out

# "artifact": base64 text chunks + source chunks (claude.ai preview); "github": .gz chunks (GitHub Pages, the default in CI)
TARGET = os.environ.get("EQ2_TARGET", "github" if os.environ.get("GITHUB_ACTIONS") else "artifact")
# "owner/name[/branch]": Edit this page opens GitHub's editor (in CI, the repository being built)
REPO = os.environ.get("EQ2_REPO", os.environ.get("GITHUB_REPOSITORY", ""))
PER_CHUNK = 300                                        # pages per data chunk
# Page types that also get a small static landing page (<type>/<slug>/index.html) that crawlers can read and the sitemap lists;
# the app's #hash routes are one URL to a search engine. Set EQ2_STATIC_TYPES to a comma list, or to "" to switch it off.
STATIC_TYPES = tuple(t for t in os.environ.get("EQ2_STATIC_TYPES", "zones,timelines,lore,housing,guides").split(",") if t.strip() and t.strip() not in ("data", "images"))

def landing(pid, p, m):
    """(title, kind, description, facts, paragraphs) for the static landing page of one page; build_page() has just run for it."""
    fm = p["fm"]; kind = fm["type"]
    facts = []
    for k, label in FIELDS.get(kind, []):
        v = fm.get(k)
        if v is None or v == "" or isinstance(v, (dict, list)): continue
        t = plain(v) if v is not True else "Yes"
        if t: facts.append((label, t[:300]))
    paras = []
    for block in re.split(r"\n\s*\n", p["body"]):
        b = block.strip()
        if not b or b[0] in "#|>-!<*{" or re.match(r"\d+\. ", b): continue
        t = plain(" ".join(b.split("\n")))
        if len(t) >= 40: paras.append(t[:600])
        if len(paras) == 2: break
    bits = [x for x in (m["m"], paras[0] if paras else m["s"]) if x]
    desc = (fm["title"] + ": " + " ".join(bits)).strip()
    desc = desc if len(desc) <= 158 else desc[:155].rsplit(" ", 1)[0] + "..."
    return fm["title"], TYPE_LABEL.get(kind, "Page"), desc, facts, paras

def main():
    index_zones()
    site = os.path.join(OUT, "site"); data_dir = os.path.join(site, "data")
    import shutil
    shutil.rmtree(data_dir, ignore_errors=True)
    for sub in ("p", "s", "i", "g"): os.makedirs(os.path.join(data_dir, sub), exist_ok=True)
    nch = max(100, -(-len(pages) // PER_CHUNK)) if TARGET == "github" else 100
    width = len(str(nch - 1))
    ext = ".json.gz" if TARGET == "github" else ".txt"
    chunks_h, chunks_s = [{} for _ in range(nch)], [{} for _ in range(nch)]
    by_type, search, counts = {}, [], {}
    sx = {}                                                # release name -> index (search rows store the index)
    base = sitefiles.site_url(ROOT, REPO) if TARGET == "github" else ""
    static = TARGET == "github" and bool(STATIC_TYPES)
    for ty in STATIC_TYPES: shutil.rmtree(os.path.join(site, ty), ignore_errors=True)
    sitemap_urls, nstatic = [("/", datetime.date.today().isoformat())], 0
    for pid, p in pages.items():
        h, m = build_page(pid, p)
        if static and pid.split("/")[0] in STATIC_TYPES:
            title, kname, desc, facts, paras = landing(pid, p, m)
            d = os.path.join(site, pid); os.makedirs(d, exist_ok=True)
            open(os.path.join(d, "index.html"), "w", encoding="utf-8").write(sitefiles.landing_html(
                title, kname, desc, facts, paras, hid(pid), base + "/" + pid + "/" if base else "", p["fm"].get("source")))
            sitemap_urls.append(("/" + pid + "/", str((p["fm"].get("source") or {}).get("revised", ""))[:10])); nstatic += 1
        c = fnv(pid) % nch
        chunks_h[c][pid] = h
        if TARGET != "github" or not REPO: chunks_s[c][pid] = {"src": p["src"], "path": p["path"]}
        ty = pid.split("/")[0]
        by_type.setdefault(ty, {})[pid] = [m["t"], m["k"], m["m"], m["s"], m["lvl"], m["d"], m["z"], m["x"]] + ([1] if m["xe"] else [])
        # search row: id, title, kind, zone, release index (-1 = none), level, then aliases
        xi = sx.setdefault(m["x"], len(sx)) if m["x"] else -1
        search.append([pid, m["t"], m["k"], m["z"], xi, m["lvl"][:16]] + list(m["a"] or []))
        counts.setdefault(ty, {}); counts[ty][m["x"]] = counts[ty].get(m["x"], 0) + 1
    total = 0
    def put(path, obj):
        raw = gzip.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0)   # mtime=0: same input, same bytes, so git can reuse unchanged files between builds
        if TARGET != "github": raw = base64.b64encode(raw)   # artifacts serve text, not binary: gzip + base64
        open(path + ext, "wb").write(raw)
        return len(raw)
    for c in range(nch):
        total += put(os.path.join(data_dir, "p", str(c).zfill(width)), chunks_h[c])
        if chunks_s[c]: total += put(os.path.join(data_dir, "s", str(c).zfill(width)), chunks_s[c])
    isz = 0
    for ty, d in by_type.items(): isz += put(os.path.join(data_dir, "i", ty), d)
    ssz = put(os.path.join(data_dir, "search"), search)
    shards, tiers, types, stat_count = gear_index()
    gear = []
    for n, ((kind, slot), rows) in enumerate(sorted(shards.items(), key=lambda kv: (kv[0][0], -len(kv[1])))):
        isz += put(os.path.join(data_dir, "g", str(n)), rows); gear.append([GEAR_KINDS[kind], slot, len(rows)])
    isz += put(os.path.join(data_dir, "g", "index"), {"shards": gear, "classes": CLASSES, "tiers": tiers, "types": types,
                                                     "stats": sorted(stat_count, key=lambda k: -stat_count[k])})
    colls = [[pid, p["fm"]["title"], str(p["fm"].get("level", "")), plain(p["fm"].get("zone", "")), p["fm"].get("expansion", ""),
              str(p["fm"].get("collection_type", "")), [r[:3] for r in piece_rows(p["fm"]["pieces"])]]
             for pid, p in sorted(pages.items(), key=lambda kv: kv[1]["fm"]["title"].lower())
             if p["fm"]["type"] == "quest" and isinstance(p["fm"].get("pieces"), list)]
    colls = [c for c in colls if c[6]]
    csz = put(os.path.join(data_dir, "collections"), colls)
    lines = {x: {k: [[n, [[q, pages[q]["fm"]["title"], str(pages[q]["fm"].get("level", ""))] for q in l]] for n, l in groups]
                 for k, groups in L.items()} for x, L in questlines().items()}
    zones = {pid: v for pid, v in by_type.get("zones", {}).items()}
    # Hand-written news posts (data/news.json, newest first; the wiki sync never touches it), shown on the start page
    news_path = os.path.join(ROOT, "data", "news.json")
    news = [{"d": n["date"], "t": n["title"], "h": render(n["body"]),
             "src": [[x["title"], x["url"]] for x in n.get("sources", [])]}
            for n in (json.load(open(news_path, encoding="utf-8")) if os.path.exists(news_path) else [])]
    wuoshi_path = os.path.join(ROOT, "data", "wuoshi.json")
    wuoshi = json.load(open(wuoshi_path, encoding="utf-8")) if os.path.exists(wuoshi_path) else None
    calendar_path = os.path.join(ROOT, "data", "calendar.json")
    calendar = json.load(open(calendar_path, encoding="utf-8")) if os.path.exists(calendar_path) else []
    msz = put(os.path.join(data_dir, "meta"), {"chunks": nch, "width": width, "ext": ext, "counts": counts, "lines": lines,
                                               "zones": zones, "collections": len(colls), "sx": list(sx), "repo": REPO, "src": bool(any(chunks_s)),
                                               "news": news, "wuoshi": wuoshi, "calendar": calendar})
    esz = put(os.path.join(data_dir, "events"), events())
    total += isz + ssz + msz + csz + esz
    tpl = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "preview_template.html"), encoding="utf-8").read()
    tpl = tpl.replace("/*EXT*/", json.dumps(ext))
    # canonical / Open Graph addresses need the absolute site URL; without one those tags are left out rather than left empty
    tpl = tpl.replace("%%SITE_URL%%", base) if base else "\n".join(l for l in tpl.split("\n") if "%%SITE_URL%%" not in l)
    open(os.path.join(site, "index.html"), "w", encoding="utf-8").write(tpl)
    if TARGET == "github":
        sitefiles.write_robots(site, base)
        sm = sitefiles.write_sitemaps(site, base, sitemap_urls)
        open(os.path.join(site, "404.html"), "w", encoding="utf-8").write(sitefiles.not_found_html())
        print("site files: robots.txt, 404.html, %s | static landing pages: %d (%s) | site url: %s" % (", ".join(sm) or "no sitemap (no site URL)", nstatic, ",".join(STATIC_TYPES), base or "unknown"))
    nfiles = sum(len(fs) for _, _, fs in os.walk(site))
    print("pages:", len(pages), "| target:", TARGET, "| files:", nfiles, "| data: %.1f MB (type indexes %.1f, search %.1f, meta %.1f)"
          % (total / 1e6, isz / 1e6, ssz / 1e6, msz / 1e6), "| distinct links to pages not converted yet:", len(missing_links))

main()
