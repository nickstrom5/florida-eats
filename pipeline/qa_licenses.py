"""Does every place show its own license? -> prints suspects, exits 1 if any are left (run after FL_APP=1 florida.py)

A place in the app carries one DBPR license (detail file "lic"), and with it that license's inspections. When the two names share no
distinctive word (town names don't count) or say they serve different things, and the house numbers differ too, the inspections are
probably someone else's: Flagler Fish Company's license once sat on Flagler Tea Company. A second class (QA 2026-10-09): the same house
number but names that aren't one business (official.same_business), e.g. a Subway listing on Church's Chicken's license at a shared
address. Each suspect is either a real mismatch to fix in the pipeline or a known good pair to list in OK below, with why.
"""
import collections, datetime as dt, glob, json, sys
import os
import pandas as pd
from rapidfuzz import fuzz
from common import FL, DATA, norm_name, _stems, GENERIC, kind_conflict, real_share, town_words
from addr import street_nums
from listings_util import _close_words
from official import same_business
from dbpr import GROUP
from routine import CALLBACK, is_callback
import re
HOLDER = re.compile(r"\b(?:INN|HOTEL|RESORT|SUITES|MOTEL|LODGE|HILTON|MARRIOTT|HYATT|COURTYARD|SHERATON|WYNDHAM|ALOFT|CLUB|TEMPLE|HOSPITAL|UNIVERSITY|COLLEGE|SODEXO|ARAMARK|EUREST|MORRISON|CONCESSIONS?)\b")
LEGALISH = re.compile(r"\b(?:HOLDINGS?|ENTERPRISES?|GROUP|MANAGEMENT|VENTURES?|PARTNERS|INVESTMENTS?|PROPERTIES|OPERATIONS|SERVICES|SOLUTIONS|HOSPITALITY|LLC|INC|CORP)\b")

D = json.load(open(f"{DATA}/app/places.json"))
DET = {}
for f in glob.glob(f"{DATA}/app/detail-*.json"):
    DET.update(json.load(open(f)))
L = pd.read_pickle(f"{FL}/official.pkl").drop_duplicates("lic").set_index("lic")   # keys: the business name, its DBAs and legal name
VIA = json.load(open(f"{FL}/app_via.json")) if os.path.exists(f"{FL}/app_via.json") else {}
# place ids checked by hand: the same business under another name at the same spot; with a date ("8c8d3970fd80 2026-12-03"), a routine
# inspection worded as a callback (the last check)
OK = {
    "8c8d3970fd80",   # Country Creek Country Club (Estero): DBPR licenses its restaurant as THE VILLAGES OF COUNTRY CREEK, DBA CREEKSIDE
                      # RESTAURANT, on the club's grounds (21180 Country Creek Rd; the club's listing says 21131 Country Creek Dr)
    "6474e4b47a3f",   # FAT CAT Pizza + Dogs: its listing says "(Formerly Original II)"; DBPR still names the license ORIGINAL PIZZA II
    "8f47396a77cc",   # La Belle Vie CAFE: its listing says "(formerly Elm City Cafe)"; DBPR still names the license ELM CITY CAFÉ STUART
    "cf4bea7c2834",   # Lighthouse Ice Cream & Snacks / LIGHTHOUSE ICE CREAM AND TREATS: one shop, the listing gives the plaza's number
    "55239aad9cf1",   # O.E.C Japanese Express / OEC HIBACHI SUSHI: one restaurant (OEC), two descriptions
    "1168469f7fb8",   # 2000 Cafe / 2000 CAFE: the same name (all digits but "cafe", so the word test can't see it)
    "bb621e0fd79c",   # 360 Cafe / 360 CAFE: likewise
}

sus, same_addr, n = [], [], 0
for p in D["places"]:
    lic = (DET.get(p["id"]) or {}).get("lic")
    if not lic or lic not in L.index:
        continue
    n += 1
    r = L.loc[lic]
    names = [norm_name(x) for x in [p["n"], p.get("aka")] if x]
    keys = [k for k in (r["keys"] or []) + [norm_name(r["name"])] if k]
    mine = set().union(*[_stems(a) - GENERIC for a in names]) if names else set()
    theirs = set().union(*[_stems(k) - GENERIC for k in keys]) if keys else set()
    # the same name: one's words all in the other ("PIZZA HUT" / "PIZZA HUT 4275"), or a distinctive word in common that isn't just
    # the town (common.real_share: "Flagler", "Clermont"; Florida also has towns called Bell and Havana, so the subset test comes first)
    flat = lambda t: t.replace(" ", "")
    subset = any(set(a.split()) <= set(k.split()) or set(k.split()) <= set(a.split()) or flat(a) in flat(k) or flat(k) in flat(a)
                 or fuzz.ratio(flat(a), flat(k)) >= 88 for a in names for k in keys)   # "TAKEE OUTEE" / "TAKEEOUTEE", "CI CIS" / "CICIS"
    shared = subset or real_share(mine, theirs) or _close_words(mine - town_words(), theirs - town_words())
    conflict = all(kind_conflict(a, k) for a in names for k in keys)   # every pairing disagrees (a legal name may say anything)
    pa, la = p.get("a") or "", r.addr if isinstance(r.addr, str) else ""
    same_num = bool(street_nums(pa) & street_nums(la))
    if p["id"] in OK:
        continue
    if (not shared or conflict) and not same_num:
        sus.append((p["id"], p["n"], pa, lic, r["name"], la, VIA.get(p["id"], "?")))
    elif not any(same_business(a, k) for a in names for k in keys) and not HOLDER.search(str(r["name"]).upper()) \
            and not LEGALISH.search(str(r["name"]).upper()) and "legal name" not in VIA.get(p["id"], ""):
        # (a license in a hotel's or a company's name is the restaurant under the holder's name: by design, not flagged)
        same_addr.append((p["id"], p["n"], pa, lic, r["name"], la, VIA.get(p["id"], "?")))
print(f"places with a license: {n} | name and address both disagree: {len(sus)} | same address, another business's name: {len(same_addr)}")
for x in sus[:60] + same_addr[:60]:
    print("  ", x)

# the latest routine inspection is the place's own: never after its latest visit, and among its visits with the same counts, unless it is
# older than the visits listed (the app lists the newest 8). Until 2026-12-22 florida.py's merge of a place listed twice could give it the
# other license's routine date and counts.
mixed, older = [], 0
for p in D["places"]:
    v = (DET.get(p["id"]) or {}).get("in") or {}
    if not v.get("rd"):
        continue
    there = any(h[0] == v["rd"] and h[3:6] == p["in"][2:5] for h in v["h"])
    covered = v["n"] <= len(v["h"]) or v["rd"] > v["h"][-1][0]   # it would be listed
    if v["rd"] > p["in"][1] or (covered and not there):
        mixed.append((p["id"], p["n"], DET[p["id"]].get("lic"), "routine", v["rd"], *p["in"][2:5], "latest visit", p["in"][1]))
    elif not there:
        older += 1
print(f"places with another license's routine counts: {len(mixed)} | not checked, older than the visits listed: {older}")
for x in mixed[:60]:
    print("  ", x)

# and it is an inspection, not a callback that DBPR filed as a first visit (routine.py). Until 2026-12-22.3 eleven places showed a
# callback's date and its counts, mostly 0. The app lists the newest 8 visits: where the inspection is the last of them, the visit before it
# isn't there to judge by, only its wording. Worded as a callback it is printed too: look up the license's visits in
# data/fl/inspections.parquet, and if it is the inspection, add the place id with the date to OK.
Visit = collections.namedtuple("Visit", "date disp group hp im bs")


def suspect(place, h, i, whole):
    """Is visit i a callback? h: the place's listed visits, newest first; whole: these are all it has."""
    if whole or i + 1 < len(h):
        return is_callback(h[i + 1] if i + 1 < len(h) else None, h[i])
    return bool(CALLBACK.search(h[i].disp)) and f"{place} {h[i].date}" not in OK


callbacks, last = [], 0
for p in D["places"]:
    v = (DET.get(p["id"]) or {}).get("in") or {}
    h = [Visit(dt.date.fromisoformat(d), D["dispositions"][o], GROUP.get(D["dispositions"][o]), *c) for d, _, o, *c in v.get("h") or []]
    on = [i for i, x in enumerate(h) if str(x.date) == v.get("rd") and [x.hp, x.im, x.bs] == p["in"][2:5]]
    whole = v.get("n", 0) <= len(h)
    cut = not whole and on == [len(h) - 1]
    last += cut
    if on and all(suspect(p["id"], h, i, whole) for i in on):
        callbacks.append((p["id"], p["n"], DET[p["id"]].get("lic"), "routine", v["rd"], h[on[0]].disp, *p["in"][2:5],
                          *["the visit before isn't listed: look it up"] * cut))
print(f"places with a callback's counts as their routine inspection's: {len(callbacks)} | judged by its wording alone: {last}")
for x in callbacks[:60]:
    print("  ", x)
sys.exit(1 if sus or same_addr or mixed or callbacks else 0)
