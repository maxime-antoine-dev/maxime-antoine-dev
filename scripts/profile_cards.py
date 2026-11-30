#!/usr/bin/env python3
"""Render the profile's activity cards, light and dark, from the GitHub GraphQL API.

Env:
  GH_TOKEN          classic PAT (repo, read:org, read:user). It must be a token that
                    sees private and organisation contributions: the gh CLI's own
                    OAuth token reports most of them as "restricted" instead.
  WAKATIME_SHARE_URLS  optional, whitespace-separated WakaTime "embeddable chart" JSON URLs
                    (Settings → Share). WakaTime refuses API keys outside its editor
                    plugins, so the card reads these public share feeds instead. Each feed
                    is recognised by its shape: daily coding activity, weekdays, or a
                    breakdown (languages, editors, categories or operating systems).

Writes cards/{overview-all,yearly,overview,contributions,monthly,languages}-{light,dark}.svg
(the first two all-time, overview to monthly the last 12 months), and
cards/wakatime-{light,dark}.svg when share URLs are configured (a waiting message
until WakaTime has data).
Standard library only; no repository name is ever written to a card.
"""
import base64
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from xml.sax.saxutils import escape

LOGIN = "maxime-antoine-dev"
OUT = "cards"
# "All time" starts here: before it, one contribution in 2019 (sign-up day) and three empty years.
FIRST_YEAR = 2023
W = 840
PAD = 20
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"
# Markup, notebooks and tooling: they inflate byte counts without being "languages I write".
IGNORED = {
    "HTML", "CSS", "SCSS", "Sass", "Less", "Jupyter Notebook", "Dockerfile", "Shell",
    "MDX", "PLpgSQL", "Handlebars", "EJS", "Makefile", "Procfile", "Batchfile",
    "PowerShell", "Smarty", "Twig", "Hack",
}
THEMES = {
    "light": dict(text="#1f2328", muted="#59636e", border="#d1d9e0", grid="#eaeef2",
                  tile="#f6f8fa", bar="#4ac26b", peak="#1a7f37", avg="#818b98", other="#c5ccd3"),
    "dark": dict(text="#f0f6fc", muted="#9198a1", border="#3d444d", grid="#262c36",
                 tile="#151b23", bar="#2ea043", peak="#56d364", avg="#656c76", other="#3d444d"),
}

TOKEN = os.environ.get("GH_TOKEN", "")


# ---------------------------------------------------------------- data

def gql(query, **variables):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {TOKEN}", "Content-Type": "application/json",
                 "User-Agent": "profile-cards"},
    )
    with urllib.request.urlopen(req, timeout=90) as res:
        body = json.load(res)
    if body.get("errors"):
        raise RuntimeError(json.dumps(body["errors"])[:500])
    return body["data"]


def search_count(q):
    return gql("query($q:String!){ search(query:$q, type:ISSUE, first:1){ issueCount } }",
               q=q)["search"]["issueCount"]


def day_stats(days):
    """Active days, streaks and busiest day over consecutive (date, count) pairs."""
    counts = [c for _, c in days]
    longest = run = 0
    for c in counts:
        run = run + 1 if c else 0
        longest = max(longest, run)
    current = 0
    for c in reversed(counts[:-1] if counts[-1] == 0 else counts):  # today may not have started
        if not c:
            break
        current += 1
    best_day, best = max(days, key=lambda d: d[1])
    return dict(active=sum(1 for c in counts if c), longest=longest, current=current,
                best=best, best_day=best_day)


def activity():
    data = gql("""query($login:String!){ user(login:$login){ contributionsCollection{
        totalCommitContributions restrictedContributionsCount
        contributionCalendar{ totalContributions weeks{ contributionDays{ date contributionCount } } } } } }""",
               login=LOGIN)["user"]["contributionsCollection"]
    weeks = [[(dt.date.fromisoformat(d["date"]), d["contributionCount"]) for d in w["contributionDays"]]
             for w in data["contributionCalendar"]["weeks"]]
    days = [d for w in weeks for d in w]
    s = day_stats(days)

    total = data["contributionCalendar"]["totalContributions"]
    since = days[0][0].isoformat()
    # Both PR numbers from the same search, over the same period, so "merged" is a subset of "opened".
    opened = search_count(f"is:pr author:{LOGIN} created:>={since}")
    merged = search_count(f"is:pr author:{LOGIN} is:merged created:>={since}")
    print(f"calendar {since}..{days[-1][0]}: total={total} commits={data['totalCommitContributions']} "
          f"restricted={data['restrictedContributionsCount']} prs opened={opened} merged={merged} "
          f"active={s['active']}/{len(days)} longest={s['longest']} current={s['current']} "
          f"best={s['best']}@{s['best_day']}")
    return dict(weeks=weeks, days=len(days), total=total, commits=data["totalCommitContributions"],
                opened=opened, merged=merged, per_active_day=total / s["active"] if s["active"] else 0.0, **s)


def all_time():
    """Every year since FIRST_YEAR, one query each: a collection spans one year at most."""
    years = gql("query($login:String!){ user(login:$login){ contributionsCollection{ contributionYears } } }",
                login=LOGIN)["user"]["contributionsCollection"]["contributionYears"]
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    days, per_year, commits, restricted = [], [], 0, 0
    # Every year, so a silent one cannot join two streaks.
    for year in range(max(min(years), FIRST_YEAR), now.year + 1):
        start = dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc)
        end = min(dt.datetime(year, 12, 31, 23, 59, 59, tzinfo=dt.timezone.utc), now)
        data = gql("""query($login:String!, $start:DateTime!, $end:DateTime!){ user(login:$login){
            contributionsCollection(from:$start, to:$end){ totalCommitContributions restrictedContributionsCount
              contributionCalendar{ totalContributions weeks{ contributionDays{ date contributionCount } } } } } }""",
                   login=LOGIN, start=start.isoformat(), end=end.isoformat())["user"]["contributionsCollection"]
        calendar = data["contributionCalendar"]
        days += [(dt.date.fromisoformat(d["date"]), d["contributionCount"])
                 for w in calendar["weeks"] for d in w["contributionDays"]]
        per_year.append((year, calendar["totalContributions"]))
        commits += data["totalCommitContributions"]
        restricted += data["restrictedContributionsCount"]
    days.sort()
    first = next((i for i, (_, c) in enumerate(days) if c), 0)
    days = days[first:]  # from the first contribution, so "active days of N" means something
    s = day_stats(days)

    total = sum(n for _, n in per_year)
    opened = search_count(f"is:pr author:{LOGIN} created:>={FIRST_YEAR}-01-01")
    merged = search_count(f"is:pr author:{LOGIN} is:merged created:>={FIRST_YEAR}-01-01")
    print(f"all time {days[0][0]}..{days[-1][0]}: total={total} commits={commits} restricted={restricted} "
          f"prs opened={opened} merged={merged} active={s['active']}/{len(days)} longest={s['longest']} "
          f"best={s['best']}@{s['best_day']} years={per_year}")
    return dict(per_year=per_year, since=days[0][0], last_day=days[-1][0], days=len(days), total=total,
                commits=commits, opened=opened, merged=merged,
                per_active_day=total / s["active"] if s["active"] else 0.0, **s)


def languages():
    query = """query($login:String!, $after:String){ user(login:$login){
        repositories(first:20, after:$after, isFork:false, ownerAffiliations:[OWNER, ORGANIZATION_MEMBER]){
          pageInfo{ hasNextPage endCursor }
          nodes{ languages(first:12, orderBy:{field:SIZE, direction:DESC}){ edges{ size node{ name color } } } } } } }"""
    sizes, colors, after, repos = {}, {}, None, 0
    while True:  # 20 per page: 100 times out once organisation repositories are included
        page = gql(query, login=LOGIN, after=after)["user"]["repositories"]
        for node in page["nodes"]:
            repos += 1
            for edge in node["languages"]["edges"]:
                name = edge["node"]["name"]
                if name in IGNORED:
                    continue
                sizes[name] = sizes.get(name, 0) + edge["size"]
                colors[name] = edge["node"]["color"] or "#8b949e"
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    total = sum(sizes.values()) or 1
    ranked = sorted(sizes.items(), key=lambda kv: -kv[1])
    top = [(n, s / total, colors[n]) for n, s in ranked[:7]]
    rest = sum(s for _, s in ranked[7:]) / total
    if rest > 0.0005:
        top.append(("Other", rest, None))
    print(f"languages: {repos} repositories, {len(sizes)} languages, top={[(n, round(p * 100, 1)) for n, p, _ in top]}")
    return top


EDITORS = {"VS Code", "Cursor", "Claude Code", "Zed", "Vim", "Neovim", "Emacs", "Xcode", "Android Studio",
           "IntelliJ IDEA", "WebStorm", "PyCharm", "PhpStorm", "GoLand", "Rider", "CLion", "DataGrip",
           "Sublime Text", "Terminal", "Windsurf", "Jupyter", "Visual Studio", "Chrome", "Firefox", "Figma"}
SYSTEMS = {"Mac", "Linux", "Windows", "WSL", "Android", "iOS"}
CATEGORIES = {"Coding", "Building", "Indexing", "Debugging", "Browsing", "Running Tests", "Writing Tests",
              "Manual Testing", "Writing Docs", "Code Reviewing", "Communicating", "Researching", "Learning",
              "Designing", "Planning", "AI Coding", "Meeting", "Supporting"}


FALLBACK_COLORS = ["#8250df", "#bf3989", "#d4a72c", "#0598bc", "#e16f24", "#1f883d", "#6e7781"]


def breakdown_title(names):
    for title, known in (("Editors", EDITORS), ("Operating systems", SYSTEMS), ("Categories", CATEGORIES)):
        if sum(n in known for n in names) * 2 > len(names):
            return title
    return "Languages"


def seconds_of(item):
    for path in (("total_seconds",), ("grand_total", "total_seconds"), ("average", "seconds")):
        value = item
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, (int, float)):
            return value
    return None


def wakatime():
    urls = os.environ.get("WAKATIME_SHARE_URLS", "").split()
    if not urls:
        print("wakatime: no share url, card skipped")
        return None
    w = {"days": [], "weekdays": [], "breakdown": [], "breakdown_title": None}
    for n, url in enumerate(urls, 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "profile-cards"})
            with urllib.request.urlopen(req, timeout=60) as res:
                body = json.load(res)
        except (urllib.error.URLError, ValueError) as err:
            print(f"wakatime: feed {n} failed ({err.__class__.__name__})")
            continue
        if "weekdays" in body:
            items = body.get("weekdays") or []
            w["weekdays"] = [(i.get("name", "?"), seconds_of(i)) for i in items if seconds_of(i) is not None]
            print(f"wakatime: feed {n} = weekdays, status={body.get('status')}, "
                  f"items={len(items)}, keys={sorted(items[0]) if items else []}")
            continue
        data = body.get("data") or []
        if data and isinstance(data[0], dict) and "grand_total" in data[0]:
            w["days"] = [(dt.date.fromisoformat(d["range"]["date"]), d["grand_total"]["total_seconds"] or 0)
                         for d in data]
            print(f"wakatime: feed {n} = daily activity, {len(data)} days, "
                  f"{sum(s for _, s in w['days']) / 3600:.1f} h")
        else:
            w["breakdown"] = [(x["name"], (x.get("percent") or 0) / 100, x.get("color"))
                              for x in data if isinstance(x, dict) and x.get("name")]
            w["breakdown_title"] = breakdown_title([name for name, _, _ in w["breakdown"]])
            print(f"wakatime: feed {n} = breakdown ({w['breakdown_title']}), items={len(w['breakdown'])}, "
                  f"keys={sorted(data[0]) if data else []}")
    return w


# ---------------------------------------------------------------- svg

def fmt(n):
    return f"{n:,}"


def days_label(n):
    return f"{n} day" if n == 1 else f"{n} days"


def svg(height, body, t, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{height}" viewBox="0 0 {W} {height}" '
            f'role="img" aria-label="{escape(title)}">'
            f'<title>{escape(title)}</title>'
            f'<style>text{{font-family:{FONT};fill:{t["text"]}}} .m{{fill:{t["muted"]}}}</style>'
            f'<rect x="0.5" y="0.5" width="{W - 1}" height="{height - 1}" rx="10" fill="none" stroke="{t["border"]}"/>'
            f'{body}</svg>')


def header(t, title, right):
    return (f'<text x="{PAD}" y="34" font-size="16" font-weight="600">{escape(title)}</text>'
            f'<text x="{W - PAD}" y="34" font-size="12" text-anchor="end" class="m">{escape(right)}</text>')


def overview_card(a, t, updated):
    tiles = [
        (fmt(a["total"]), "Contributions"),
        (fmt(a["commits"]), "Commits"),
        (fmt(a["merged"]), f"PRs merged · {fmt(a['opened'])} opened"),
        (fmt(a["active"]), f"Active days · of {a['days']}"),
        (days_label(a["longest"]), "Longest streak"),
        (days_label(a["current"]), "Current streak"),
        (fmt(a["best"]), f"Busiest day · {a['best_day'].day} {a['best_day']:%b %Y}"),
        (f"{a['per_active_day']:.1f}", "Contributions per active day"),
    ]
    return tiles_card(t, "Last 12 months",
                      f"private and organisation work included · updated {updated.day} {updated:%b %Y}",
                      tiles, "Last 12 months of GitHub activity")


def overview_all_card(a, t, updated):
    busiest_year, in_year = max(a["per_year"], key=lambda p: p[1])
    tiles = [
        (fmt(a["total"]), "Contributions"),
        (fmt(a["commits"]), "Commits"),
        (fmt(a["merged"]), f"PRs merged · {fmt(a['opened'])} opened"),
        (fmt(a["active"]), f"Active days · of {fmt(a['days'])}"),
        (days_label(a["longest"]), "Longest streak"),
        (fmt(in_year), f"Busiest year · {busiest_year}"),
        (fmt(a["best"]), f"Busiest day · {a['best_day'].day} {a['best_day']:%b %Y}"),
        (f"{a['per_active_day']:.1f}", "Contributions per active day"),
    ]
    return tiles_card(t, "All time",
                      f"since {a['since']:%b %Y} · private and organisation work included · "
                      f"updated {updated.day} {updated:%b %Y}",
                      tiles, "All-time GitHub activity")


def tiles_card(t, title, right, tiles, aria):
    cols, gap, th, top = 4, 12, 72, 54
    tw = (W - 2 * PAD - (cols - 1) * gap) / cols
    body = [header(t, title, right)]
    for i, (value, label) in enumerate(tiles):
        x = PAD + (i % cols) * (tw + gap)
        y = top + (i // cols) * (th + gap)
        body.append(f'<rect x="{x:.1f}" y="{y}" width="{tw:.1f}" height="{th}" rx="8" fill="{t["tile"]}"/>'
                    f'<text x="{x + 16:.1f}" y="{y + 33}" font-size="24" font-weight="600">{escape(value)}</text>'
                    f'<text x="{x + 16:.1f}" y="{y + 55}" font-size="12" class="m">{escape(label)}</text>')
    height = top + 2 * th + gap + PAD
    return svg(height, "".join(body), t, aria)


def nice_step(maximum, ticks=4):
    raw = max(maximum, 1) / ticks
    mag = 10 ** (len(str(int(raw))) - 1)
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            step = m * mag
            return int(step) if step == int(step) else step
    return int(10 * mag)


def contributions_card(a, t):
    weeks = a["weeks"]
    totals = [sum(c for _, c in w) for w in weeks]
    step = nice_step(max(totals))
    ymax = step * 4
    left, right, top, bottom = PAD + 34, W - PAD, 62, 232
    slot = (right - left) / len(weeks)
    bar = slot * 0.7
    y = lambda v: bottom - (bottom - top) * v / ymax
    avg = sum(totals) / len(totals)
    peak = max(range(len(totals)), key=totals.__getitem__)

    body = [header(t, "Contributions per week",
                   f"{fmt(a['total'])} in the last 12 months · {avg:,.0f} a week on average")]
    for i in range(5):
        v = step * i
        body.append(f'<line x1="{left}" x2="{right}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{t["grid"]}"/>'
                    f'<text x="{left - 8}" y="{y(v) + 4:.1f}" font-size="11" text-anchor="end" class="m">{fmt(v)}</text>')
    for i, v in enumerate(totals):
        if not v:
            continue
        x = left + i * slot + (slot - bar) / 2
        h = max(bottom - y(v), 2)
        body.append(f'<rect x="{x:.1f}" y="{bottom - h:.1f}" width="{bar:.1f}" height="{h:.1f}" rx="2" '
                    f'fill="{t["peak"] if i == peak else t["bar"]}"><title>Week of {weeks[i][0][0].day} {weeks[i][0][0]:%b %Y}: {fmt(v)}</title></rect>')
    px = left + peak * slot + slot / 2
    anchor = "end" if peak > len(weeks) * 0.8 else "middle"
    body.append(f'<text x="{px:.1f}" y="{y(totals[peak]) - 7:.1f}" font-size="11" font-weight="600" '
                f'text-anchor="{anchor}">{fmt(totals[peak])}</text>')
    body.append(f'<line x1="{left}" x2="{right}" y1="{y(avg):.1f}" y2="{y(avg):.1f}" stroke="{t["avg"]}" '
                f'stroke-dasharray="4 4"/>')
    last = -99
    for i, w in enumerate(weeks):
        first = w[0][0]
        if (i == 0 or first.month != weeks[i - 1][0][0].month) and i - last >= 3:
            label = f"{first:%b}" if first.month != 1 or i == 0 else f"{first:%b %Y}"
            body.append(f'<text x="{left + i * slot:.1f}" y="{bottom + 20}" font-size="11" class="m">{label}</text>')
            last = i
    return svg(bottom + 20 + PAD, "".join(body), t, "Contributions per week over the last 12 months")


def monthly_card(a, t):
    by_month = {}
    for w in a["weeks"]:
        for d, c in w:
            by_month[(d.year, d.month)] = by_month.get((d.year, d.month), 0) + c
    months = sorted(by_month)[-12:]  # the calendar starts a year ago today: drop that stub month
    totals = [by_month[m] for m in months]
    last_day = a["weeks"][-1][-1][0]
    partial = (last_day + dt.timedelta(days=1)).month == last_day.month  # current month not over yet
    complete = totals[:-1] if partial else totals
    avg = sum(complete) / len(complete)
    peak = max(range(len(complete)), key=complete.__getitem__)

    step = nice_step(max(totals))
    ymax = step * 4
    left, right, top, bottom = PAD + 40, W - PAD, 62, 232
    slot = (right - left) / len(months)
    bar = slot * 0.62
    y = lambda v: bottom - (bottom - top) * v / ymax
    py, pm = months[peak]
    body = [header(t, "Contributions per month",
                   f"busiest: {dt.date(py, pm, 1):%B %Y} · {avg:,.0f} a month on average")]
    for i in range(5):
        v = step * i
        body.append(f'<line x1="{left}" x2="{right}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{t["grid"]}"/>'
                    f'<text x="{left - 8}" y="{y(v) + 4:.1f}" font-size="11" text-anchor="end" class="m">{fmt(v)}</text>')
    body.append(f'<line x1="{left}" x2="{right}" y1="{y(avg):.1f}" y2="{y(avg):.1f}" stroke="{t["avg"]}" '
                f'stroke-dasharray="4 4"/>')
    for i, ((yr, mo), v) in enumerate(zip(months, totals)):
        cx = left + i * slot + slot / 2
        month = dt.date(yr, mo, 1)
        so_far = partial and i == len(months) - 1
        if v:
            h = max(bottom - y(v), 2)
            faded = ' opacity="0.55"' if so_far else ""
            body.append(f'<rect x="{cx - bar / 2:.1f}" y="{bottom - h:.1f}" width="{bar:.1f}" height="{h:.1f}" rx="3" '
                        f'fill="{t["peak"] if i == peak else t["bar"]}"{faded}>'
                        f'<title>{month:%B %Y}: {fmt(v)}{" so far" if so_far else ""}</title></rect>')
        weight = ' font-weight="600"' if i == peak else ' class="m"'
        body.append(f'<text x="{cx:.1f}" y="{y(v) - 7:.1f}" font-size="11" text-anchor="middle"{weight}>{fmt(v)}</text>')
        label = f"{month:%b}" + (" so far" if so_far else "")
        body.append(f'<text x="{cx:.1f}" y="{bottom + 20}" font-size="11" text-anchor="middle" class="m">{label}</text>')
        if i == 0 or mo == 1:
            body.append(f'<text x="{cx:.1f}" y="{bottom + 34}" font-size="10" text-anchor="middle" class="m">{yr}</text>')
    return svg(bottom + 34 + PAD, "".join(body), t, "Contributions per month over the last 12 months")


def yearly_card(a, t):
    years = a["per_year"]
    totals = [n for _, n in years]
    peak = max(range(len(totals)), key=totals.__getitem__)
    step = nice_step(max(totals))
    ymax = step * 4
    left, right, top, bottom = PAD + 40, W - PAD, 62, 232
    slot = (right - left) / len(years)
    bar = min(slot * 0.62, 72)
    y = lambda v: bottom - (bottom - top) * v / ymax
    body = [header(t, "Contributions per year",
                   f"{fmt(a['total'])} since {a['since']:%b %Y} · busiest: {years[peak][0]}")]
    for i in range(5):
        v = step * i
        body.append(f'<line x1="{left}" x2="{right}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{t["grid"]}"/>'
                    f'<text x="{left - 8}" y="{y(v) + 4:.1f}" font-size="11" text-anchor="end" class="m">{fmt(v)}</text>')
    for i, (yr, v) in enumerate(years):
        cx = left + i * slot + slot / 2
        so_far = " so far" if yr == a["last_day"].year else ""
        if v:
            h = max(bottom - y(v), 2)
            body.append(f'<rect x="{cx - bar / 2:.1f}" y="{bottom - h:.1f}" width="{bar:.1f}" height="{h:.1f}" rx="3" '
                        f'fill="{t["peak"] if i == peak else t["bar"]}"><title>{yr}: {fmt(v)}{so_far}</title></rect>')
        weight = ' font-weight="600"' if i == peak else ' class="m"'
        body.append(f'<text x="{cx:.1f}" y="{y(v) - 7:.1f}" font-size="11" text-anchor="middle"{weight}>{fmt(v)}</text>'
                    f'<text x="{cx:.1f}" y="{bottom + 20}" font-size="11" text-anchor="middle" class="m">{yr}{so_far}</text>')
    return svg(bottom + 20 + PAD, "".join(body), t, f"Contributions per year since {a['since']:%b %Y}")


def language_bar(items, t, top):
    left, right, h = PAD, W - PAD, 10
    width = right - left
    parts, x = [], left
    for name, share, color in items:
        w = width * share
        parts.append(f'<rect x="{x:.2f}" y="{top}" width="{max(w, 0):.2f}" height="{h}" fill="{color or t["other"]}"/>')
        x += w
    clip = f'clip-{top}'
    bar = (f'<clipPath id="{clip}"><rect x="{left}" y="{top}" width="{width}" height="{h}" rx="5"/></clipPath>'
           f'<g clip-path="url(#{clip})">{"".join(parts)}</g>')
    cols, row_h = 4, 24
    col_w = width / cols
    legend = []
    for i, (name, share, color) in enumerate(items):
        cx = left + (i % cols) * col_w
        cy = top + h + 30 + (i // cols) * row_h
        legend.append(f'<circle cx="{cx + 5:.1f}" cy="{cy - 4}" r="5" fill="{color or t["other"]}"/>'
                      f'<text x="{cx + 16:.1f}" y="{cy}" font-size="13">{escape(name)}</text>'
                      f'<text x="{cx + col_w - 18:.1f}" y="{cy}" font-size="12" text-anchor="end" class="m">'
                      f'{share * 100:.1f}%</text>')
    rows = (len(items) + cols - 1) // cols
    return bar + "".join(legend), top + h + 30 + (rows - 1) * row_h + PAD - 2


def languages_card(items, t):
    body, bottom = language_bar(items, t, 56)
    return svg(bottom, header(t, "Languages", "by code size · personal and organisation repositories") + body,
               t, "Most used languages")


def duration(seconds):
    h, m = divmod(int(round(seconds / 60)), 60)
    return f"{h} h {m:02d}" if h else f"{m} min"


def wakatime_card(w, t):
    days, weekdays, breakdown = w["days"], w["weekdays"], w["breakdown"]
    total = sum(s for _, s in days)
    coding_days = sum(1 for _, s in days if s)
    right = (f"last {len(days)} days · {duration(total)} · {duration(total / coding_days)} per coding day · via WakaTime"
             if total else "via WakaTime")
    body = [header(t, "Coding time", right)]
    if not (total or breakdown or any(s for _, s in weekdays)):
        body.append(f'<text x="{PAD}" y="68" font-size="13" class="m">Collecting data: the first numbers '
                    f'appear after a day of coding.</text>')
        return svg(92, "".join(body), t, "Coding time (WakaTime)")

    bottom = 44
    if total:  # daily bars, in hours
        hours = [s / 3600 for _, s in days]
        step = nice_step(max(hours))
        ymax = step * 4
        left, right_x, top, bottom = PAD + 34, W - PAD, 62, 192
        slot = (right_x - left) / len(days)
        bar = slot * 0.66
        y = lambda v: bottom - (bottom - top) * v / ymax
        for i in range(5):
            v = step * i
            body.append(f'<line x1="{left}" x2="{right_x}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{t["grid"]}"/>'
                        f'<text x="{left - 8}" y="{y(v) + 4:.1f}" font-size="11" text-anchor="end" class="m">{v:g} h</text>')
        for i, ((day, s), v) in enumerate(zip(days, hours)):
            cx = left + i * slot + slot / 2
            if v:
                h = max(bottom - y(v), 2)
                body.append(f'<rect x="{cx - bar / 2:.1f}" y="{bottom - h:.1f}" width="{bar:.1f}" height="{h:.1f}" '
                            f'rx="2" fill="{t["bar"]}"><title>{day.day} {day:%b}: {duration(s)}</title></rect>')
            if i % 7 == 0:
                body.append(f'<text x="{cx:.1f}" y="{bottom + 18}" font-size="11" text-anchor="middle" class="m">'
                            f'{day.day} {day:%b}</text>')
        bottom += 18
    if breakdown:
        top = bottom + 48
        body.append(f'<text x="{PAD}" y="{top - 12}" font-size="13" font-weight="600">{w["breakdown_title"]}</text>')
        spare = iter(FALLBACK_COLORS)  # share feeds may omit colours: keep each slice distinct
        items = [(name, share, color or next(spare, None)) for name, share, color in breakdown[:7]]
        rest = sum(share for _, share, _ in breakdown[7:])
        if rest > 0.0005:
            items.append(("Other", rest, None))
        part, bottom = language_bar(items, t, top)
        body.append(part)
        bottom -= PAD - 2
    if any(s for _, s in weekdays):
        top = bottom + 48
        body.append(f'<text x="{PAD}" y="{top - 12}" font-size="13" font-weight="600">By weekday</text>')
        peak = max(s for _, s in weekdays)
        col = (W - 2 * PAD) / len(weekdays)
        for i, (name, s) in enumerate(weekdays):
            cx = PAD + i * col + col / 2
            h = 46 * s / peak if peak else 0
            body.append(f'<rect x="{cx - 14:.1f}" y="{top + 46 - h:.1f}" width="28" height="{max(h, 2):.1f}" rx="3" '
                        f'fill="{t["peak"] if s == peak else t["bar"]}"/>'
                        f'<text x="{cx:.1f}" y="{top + 62}" font-size="11" text-anchor="middle" class="m">{escape(name[:3])}</text>'
                        f'<text x="{cx:.1f}" y="{top + 76}" font-size="11" text-anchor="middle">{duration(s)}</text>')
        bottom = top + 76
    return svg(bottom + PAD, "".join(body), t, "Coding time (WakaTime)")


# ---------------------------------------------------------------- main

def main():
    if not TOKEN:
        sys.exit("GH_TOKEN is not set")
    os.makedirs(OUT, exist_ok=True)
    today = dt.date.today()
    a, everything, langs, waka = activity(), all_time(), languages(), wakatime()
    for name, t in THEMES.items():
        files = {"overview-all": overview_all_card(everything, t, today), "yearly": yearly_card(everything, t),
                 "overview": overview_card(a, t, today), "contributions": contributions_card(a, t),
                 "monthly": monthly_card(a, t), "languages": languages_card(langs, t)}
        if waka:
            files["wakatime"] = wakatime_card(waka, t)
        for card, content in files.items():
            with open(f"{OUT}/{card}-{name}.svg", "w", encoding="utf-8") as f:
                f.write(content)
    print("written:", sorted(os.listdir(OUT)))


if __name__ == "__main__":
    main()
