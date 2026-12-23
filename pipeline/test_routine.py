"""Tests for routine.py: a callback DBPR files as a first visit is never the latest routine inspection.
Run: ../.venv/bin/python test_routine.py   (exits 1 on any failure; qa_licenses.py checks the finished data for the same thing)

Every row is DBPR's own (public records) unless the case's name says INVENTED, as the builder reads them: DBPR's files of 21 December
2026, but July 2025 to June 2026 as DBPR had it on 7 October. A row is a visit: date, inspection number, visit number, disposition,
high-priority / intermediate / basic violations, and what kind of visit unless it is "Routine - Food". A history has every visit of the
licence from its first row to its last; earlier and later ones are left out.
"""
import ast
import collections
import contextlib
import datetime as dt
import io
import os
import re
import sys
import types

import pandas as pd

from routine import CALLBACK, _found, latest_routine, same_day, to_look_at

DONE, WARN, COMPLAINT, CLOSE = ("Inspection Completed - No Further Action", "Warning Issued", "Administrative complaint recommended",
                                "Emergency order recommended")
CB, CB_MORE, CB_COMPLAINT, CB_EO = ("Call Back - Complied", "Call Back - Extension given, pending", "Call Back - Admin. complaint recommended",
                                    "Emergency Order Callback Complied")
GROUP = {DONE: "met", CB: "met", CB_EO: "met", WARN: "followup", COMPLAINT: "followup", CB_MORE: "followup", CB_COMPLAINT: "followup",
         CLOSE: "closed", "Emergency Order Callback Not Complied": "closed"}   # as in dbpr.py; "Assigned to Inspector" has no result
FULL, PARTIAL, BLANK = "Complaint Full", "Complaint Partial", (float("nan"),) * 3   # DBPR leaves the counts of a few visits blank
Visit = collections.namedtuple("Visit", "date insp_no visit disp hp im bs itype group")


def rows(*rs):
    return [Visit(dt.date.fromisoformat(r[0]), r[1], r[2], r[3], *r[4], r[5] if len(r) > 5 else "Routine - Food", GROUP.get(r[3], float("nan")))
            for r in rs]


cases = {   # name: (visits, oldest first; the date and counts of the latest routine inspection, or None)
    # a callback under a new number is skipped
    "Pho Boca: second callback, new number": (rows(
        ("2026-04-06", 3680823, 1, DONE, (2, 3, 3)), ("2026-09-28", 3738427, 1, COMPLAINT, (5, 3, 1)),
        ("2026-09-29", 3738427, 2, CB_COMPLAINT, (4, 3, 1)), ("2026-09-30", 3780495, 1, CB, (0, 0, 0))), ("2026-09-28", 5, 3, 1)),
    "Mangia Clam Bar: a callback with a callback of its own": (rows(
        ("2026-09-16", 3713120, 1, COMPLAINT, (4, 1, 0)), ("2026-09-17", 3777431, 1, CB_COMPLAINT, (0, 0, 0)),
        ("2026-09-18", 3777431, 2, CB, (0, 0, 0))), ("2026-09-16", 4, 1, 0)),
    "Il Girasole: the day after a visit that left nothing open": (rows(
        ("2025-04-02", 3563253, 1, DONE, (1, 2, 0)), ("2025-10-17", 3631393, 1, DONE, (4, 3, 1)),
        ("2025-10-18", 3675329, 1, CB, (0, 0, 0))), ("2025-10-17", 4, 3, 1)),
    "Super 8, Lake City: 27 days after a visit that left nothing open": (rows(
        ("2024-07-18", 3441617, 1, DONE, (0, 3, 4)), ("2024-08-14", 3485167, 1, CB, (0, 0, 0))), ("2024-07-18", 0, 3, 4)),
    "City Market Bistro: the callback filed twice": (rows(
        ("2026-08-20", 3743064, 1, WARN, (5, 3, 5)), ("2026-08-21", 3743064, 2, CB_MORE, (0, 2, 2)),
        ("2026-10-21", 3743064, 3, CB, (0, 0, 0)), ("2026-10-21", 3769439, 1, CB, (0, 0, 0))), ("2026-08-20", 5, 3, 5)),
    "Sushi Bombs: 102 days after a warning still open": (rows(
        ("2024-02-26", 3402135, 1, DONE, (1, 4, 3)), ("2024-07-15", 3470916, 1, WARN, (2, 5, 8)),
        ("2024-10-25", 3484118, 1, CB, (0, 0, 0))), ("2024-07-15", 2, 5, 8)),
    "J's Kitchen: 'Callback' in one word": (rows(
        ("2023-11-28", 3358326, 1, CLOSE, (2, 4, 11)), ("2023-12-01", 3358326, 2, "Emergency Order Callback Not Complied", (2, 4, 11)),
        ("2023-12-02", 3358326, 3, "Emergency Order Callback Not Complied", (2, 4, 11)),
        ("2023-12-04", 3358326, 4, "Emergency Order Callback Not Complied", (2, 4, 11)),
        ("2023-12-05", 3358326, 5, "Emergency Order Callback Not Complied", (2, 4, 11)),
        ("2023-12-06", 3358326, 6, CB_EO, (0, 1, 4)), ("2023-12-06", 3408343, 1, CB_EO, (0, 0, 0))), ("2023-11-28", 2, 4, 11)),
    "Duffy's Sports Grill: nothing but a callback after a complaint": (rows(
        ("2023-07-11", 3372782, 1, COMPLAINT, (3, 0, 4), "Complaint Full"), ("2023-07-12", 3373632, 1, CB, (0, 0, 0))), None),
    # the routine inspection itself, worded as a callback, stays
    "Bugatti Bistro: 195 days after a visit that left nothing open": (rows(
        ("2026-02-18", 3663614, 1, DONE, (0, 0, 5)), ("2026-09-01", 3749628, 1, CB, (0, 3, 3)),
        ("2026-11-09", 3749628, 2, CB, (0, 0, 1))), ("2026-09-01", 0, 3, 3)),
    "Steak 'n Shake: the callback goes, the inspection it follows stays": (rows(
        ("2026-06-23", 3690322, 1, WARN, (3, 1, 1)), ("2026-06-26", 3690322, 2, CB, (0, 0, 0)),
        ("2026-09-16", 3746177, 1, CB_COMPLAINT, (1, 0, 6)), ("2026-09-17", 3777427, 1, CB, (0, 0, 0)),
        ("2026-11-17", 3794930, 1, DONE, (2, 0, 3), "Complaint Full")), ("2026-09-16", 1, 0, 6)),
    "Bocas Grill, Orlando: 193 days after, and it found less": (rows(
        ("2024-04-18", 3419310, 1, DONE, (1, 4, 8)), ("2024-10-28", 3571990, 1, CB_MORE, (3, 0, 8)),
        ("2025-01-07", 3571990, 2, CB, (0, 0, 0))), ("2024-10-28", 3, 0, 8)),
    "El Mariachi Loko 2: no visit before it": (rows(("2023-07-11", 1285016, 1, CB, (3, 2, 0))), ("2023-07-11", 3, 2, 0)),
    # a callback finds no more than the visit before it, so these are inspections though something was open or the visit before was recent
    "Krystal, Jacksonville: an inspection on the day of another one's callback": (rows(
        ("2024-01-22", 3310810, 9, CB_COMPLAINT, (1, 1, 0), "Food-Licensing Inspection"), ("2024-01-22", 3427257, 1, CB, (1, 4, 12)),
        ("2024-03-22", 3427257, 2, CB, (0, 0, 0))), ("2024-01-22", 1, 4, 12)),
    "Sonic, Palatka: 25 days after a complaint's callback": (rows(
        ("2023-07-13", 3314847, 3, CB_COMPLAINT, (0, 0, 3), "Complaint Full"), ("2023-08-07", 3410856, 1, CB, (1, 0, 5)),
        ("2023-10-06", 3410856, 2, CB, (0, 0, 0))), ("2023-08-07", 1, 0, 5)),
    "Village on the Green: 18 days after an inspection that left nothing open": (rows(
        ("2024-02-16", 3399694, 1, DONE, (0, 2, 3)), ("2024-03-05", 3421354, 1, CB, (0, 2, 11))), ("2024-03-05", 0, 2, 11)),
    "Baba's Halal: a callback that found one of the seven again": (rows(
        ("2024-10-08", 3471468, 3, WARN, (1, 5, 1)), ("2024-10-15", 3471468, 1, CB_MORE, (0, 1, 0))), None),
    "Domino's, West Palm Beach: worded as a callback, on the day of a complaint's callback": (rows(
        ("2025-06-27", 3590707, 1, DONE, (0, 1, 0)), ("2025-10-20", 3675378, 1, WARN, (0, 2, 1), FULL),
        ("2026-01-05", 3675378, 2, CB, (0, 0, 0), FULL), ("2026-01-14", 3689307, 1, WARN, (0, 1, 0), FULL),
        ("2026-03-16", 3634264, 1, CB, (0, 0, 0)), ("2026-03-16", 3689307, 2, CB, (0, 0, 0), FULL)), ("2025-06-27", 0, 1, 0)),
    # DBPR's files have no such case: of the two first visits worded as a closure's callback, one came the day after the closure, the other on
    # the day of the closure's own callback
    "INVENTED: 100 days after a closure": (rows(
        ("2026-01-05", 1, 1, CLOSE, (6, 2, 4)), ("2026-04-15", 2, 1, CB_EO, (0, 0, 0))), ("2026-01-05", 6, 2, 4)),
    # at the limit: where it decides in DBPR's files, the gaps nearest to it are 61 and 193 days
    "INVENTED: 75 days after a visit that left nothing open, and fewer violations though more serious": (rows(
        ("2026-01-05", 1, 1, DONE, (0, 3, 2)), ("2026-03-21", 2, 1, CB, (1, 0, 0))), ("2026-01-05", 0, 3, 2)),
    "INVENTED: 76 days after a visit that left nothing open": (rows(
        ("2026-01-05", 1, 1, DONE, (0, 3, 2)), ("2026-03-22", 2, 1, CB, (1, 0, 0))), ("2026-03-22", 1, 0, 0)),
    # blank counts on either side, which none of the 61 has: only the visit before and the days decide
    "INVENTED: its own counts are blank": (rows(
        ("2026-01-05", 1, 1, WARN, (2, 1, 0)), ("2026-01-12", 2, 1, CB, BLANK)), ("2026-01-05", 2, 1, 0)),
    "INVENTED: the counts of the visit before are blank": (rows(
        ("2026-01-05", 1, 1, WARN, (2, 1, 0)), ("2026-01-12", 1, 2, CB_MORE, BLANK), ("2026-01-19", 2, 1, CB, (0, 1, 0))),
        ("2026-01-05", 2, 1, 0)),
    # the gap routine.py names: another case's clean callback in between, so the callback seems to have found more and is kept
    "INVENTED: the known gap, which should be 2026-01-05, 5/3/1": (rows(
        ("2026-01-05", 1, 1, COMPLAINT, (5, 3, 1)), ("2026-01-12", 2, 2, CB, (0, 0, 0), FULL), ("2026-01-19", 3, 1, CB, (0, 1, 0))),
        ("2026-01-19", 0, 1, 0)),
    # as before
    "Keg Room in June: an ordinary callback, visit 2": (rows(
        ("2026-04-13", 3674767, 1, WARN, (0, 3, 5)), ("2026-06-12", 3674767, 2, CB, (0, 0, 0))), ("2026-04-13", 0, 3, 5)),
    "The Jersey Spot: a visit 2 without 'Call Back' in its wording": (rows(
        ("2026-04-08", 3694951, 1, DONE, (2, 4, 3)), ("2026-10-20", 3733643, 1, WARN, (1, 2, 6)),
        ("2026-10-20", 3733643, 2, DONE, (0, 0, 0))), ("2026-10-20", 1, 2, 6)),
    "Krystal: a new inspection the day after another": (rows(
        ("2026-09-08", 3745103, 1, COMPLAINT, (6, 3, 11)), ("2026-09-09", 3745103, 2, CB_MORE, (0, 1, 0)),
        ("2026-09-09", 3774739, 1, DONE, (2, 0, 0))), ("2026-09-09", 2, 0, 0)),
    "Chili's, Ocala: it found less than the visit before, which had left a complaint open": (rows(
        ("2026-06-16", 3591364, 1, COMPLAINT, (2, 3, 7)), ("2026-12-03", 3708066, 1, DONE, (1, 0, 3))), ("2026-12-03", 1, 0, 3)),
    "19th Hole Bar & Grill: twelve complaint visits since": (rows(
        ("2023-10-26", 3346879, 1, DONE, (0, 0, 3)), ("2024-01-18", 3416443, 1, DONE, (0, 1, 3), FULL),
        ("2024-10-03", 3559136, 1, DONE, (0, 0, 2), FULL), ("2024-11-04", 3566979, 1, DONE, (0, 1, 2), FULL),
        ("2025-01-24", 3579565, 1, WARN, (1, 1, 1), FULL), ("2025-02-05", 3579565, 2, CB, (0, 0, 0), FULL),
        ("2025-05-23", 3587946, 1, DONE, (0, 0, 2), PARTIAL), ("2025-11-04", 3678999, 1, DONE, (0, 0, 4), FULL),
        ("2025-11-17", 3681586, 1, DONE, (0, 1, 2), FULL), ("2026-01-09", 3688436, 1, DONE, (0, 0, 1), PARTIAL),
        ("2026-01-29", 3690453, 1, DONE, (1, 0, 1), PARTIAL), ("2026-05-11", 3697386, 1, DONE, (1, 1, 1), PARTIAL),
        ("2026-10-19", 3788507, 1, DONE, (0, 1, 2), FULL)), ("2023-10-26", 0, 0, 3)),
    "Casa de Amore: a complaint's first visit worded as a callback": (rows(
        ("2025-10-08", 3605009, 1, DONE, (2, 3, 1)), ("2026-03-25", 3694418, 1, WARN, (2, 4, 3), FULL),
        ("2026-04-03", 3694418, 2, CB_MORE, (0, 4, 1), FULL), ("2026-04-16", 3695934, 1, DONE, (0, 4, 1), FULL),
        ("2026-05-27", 3694418, 3, CB_COMPLAINT, (0, 2, 1), FULL), ("2026-06-30", 3694517, 1, CB, (0, 0, 0), FULL)), ("2025-10-08", 2, 3, 1)),
    "a complaint inspection only": (rows(("2026-01-14", 3689307, 1, WARN, (0, 1, 0), "Complaint Full")), None),
    "no visits": ([], None),
    # two inspections on one day: one with a result before one without, then the one that found more, then the later number
    "Mars Hot Chicken: the second record was never finished": (rows(
        ("2024-04-03", 3379534, 1, DONE, (0, 1, 3)), ("2025-03-20", 3581525, 1, DONE, (1, 1, 3), "Food-Licensing Inspection"),
        ("2025-06-25", 3589631, 1, WARN, (1, 5, 1)), ("2025-06-25", 3590564, 1, "Assigned to Inspector", (0, 0, 0))), ("2025-06-25", 1, 5, 1)),
    "INVENTED: the record without a result found more": (rows(
        ("2026-01-05", 1, 1, DONE, (0, 0, 1)), ("2026-01-05", 2, 1, "Assigned to Inspector", (3, 1, 0))), ("2026-01-05", 0, 0, 1)),
    "OP Fish House & Oyster Bar: the earlier number found more": (rows(
        ("2026-02-25", 3665945, 1, COMPLAINT, (2, 3, 7)), ("2026-02-26", 3665945, 2, CB_COMPLAINT, (1, 0, 0)),
        ("2026-02-26", 3665945, 3, CB, (0, 0, 0)), ("2026-10-20", 3748509, 1, COMPLAINT, (1, 5, 10)),
        ("2026-10-20", 3788892, 1, WARN, (1, 0, 0)), ("2026-10-21", 3788892, 2, CB, (0, 0, 0))), ("2026-10-20", 1, 5, 10)),
    "La Central Tacos: the later number found more": (rows(
        ("2026-07-29", 3726750, 1, DONE, (1, 1, 2)), ("2026-07-29", 3762438, 1, DONE, (2, 1, 4))), ("2026-07-29", 2, 1, 4)),
    "Elote 125: three, and the most violations count, not the most serious": (rows(
        ("2026-09-16", 3727193, 1, DONE, (0, 0, 0)), ("2026-09-16", 3777077, 1, DONE, (1, 0, 1)), ("2026-09-16", 3777084, 1, DONE, (0, 1, 2))),
        ("2026-09-16", 0, 1, 2)),
    "The Heron Grill: they found as many, the later number": (rows(
        ("2026-09-16", 3752902, 1, DONE, (0, 0, 1)), ("2026-09-16", 3777087, 1, WARN, (0, 1, 0)), ("2026-10-28", 3777087, 2, CB, (0, 0, 0))),
        ("2026-09-16", 0, 1, 0)),
    "Fin Bistro: the same counts twice": (rows(
        ("2026-10-29", 3750713, 1, DONE, (0, 1, 0)), ("2026-10-29", 3791792, 1, DONE, (0, 1, 0))), ("2026-10-29", 0, 1, 0)),
    "INVENTED: the later number has blank counts": (rows(
        ("2026-01-05", 1, 1, DONE, (0, 0, 0)), ("2026-01-05", 2, 1, DONE, BLANK)), ("2026-01-05", 0, 0, 0)),
    "Al Basha Grill: an unfinished record alone on its day still counts": (rows(
        ("2026-03-02", 3663603, 1, WARN, (1, 1, 4)), ("2026-05-04", 3663603, 2, CB_COMPLAINT, (0, 1, 1)),
        ("2026-10-14", 3747682, 1, "Assigned to Inspector", (2, 0, 1))), ("2026-10-14", 2, 0, 1)),
}
bad = []
for name, (visits, want) in cases.items():
    v = latest_routine(visits)
    got = v and (v.date.isoformat(), v.hp, v.im, v.bs)
    if got != want:
        bad.append(f"{name}: got {got}, want {want}")
bad += [f"counts {c}: a blank one should leave the sum unknown" for c in ((None, 1, 0), (float("nan"), 1, 0))   # the app's data, the builder's
        if _found(rows(("2026-01-05", 1, 1, WARN, c))[0]) is not None]
words = {CB: 1, CB_MORE: 1, CB_COMPLAINT: 1, CB_EO: 1, "Emergency Order Callback Not Complied": 1, "Emergency Order Callback Time Extension": 1,
         "Admin. Complaint Callback Complied": 1, DONE: 0, WARN: 0, COMPLAINT: 0, CLOSE: 0, "Administrative determination recommended": 0,
         "Assigned to Inspector": 0, "Insp. Completed - Warning Given, Pending": 0, "Not available electronically": 0,
         "Allegation Not Observed": 0, "Routine Inspection": 0, "Administrative Complaint Time Extension": 0, "Seasonal (Active/Inactive)": 0,
         "Call-Back": 1, "Complied": 0}   # DBPR's 19 since July 2023, and two it hasn't used
bad += [f"wording {w!r}: callback should be {bool(k)}" for w, k in words.items() if bool(CALLBACK.search(w)) != bool(k)]
# the visits florida.py prints for a look by hand: only where the rule decides what the place shows
look = {"Domino's, West Palm Beach: worded as a callback, on the day of a complaint's callback": [3634264],
        "Steak 'n Shake: the callback goes, the inspection it follows stays": [3746177, 3777427],
        "Bugatti Bistro: 195 days after a visit that left nothing open": [3749628],
        "Duffy's Sports Grill: nothing but a callback after a complaint": [3373632],
        "INVENTED: the known gap, which should be 2026-01-05, 5/3/1": [3],
        "Keg Room in June: an ordinary callback, visit 2": [], "Krystal: a new inspection the day after another": [],
        "Casa de Amore: a complaint's first visit worded as a callback": []}
later = rows(("2025-04-09", 3463088, 1, DONE, (4, 5, 17)))   # Bocas Grill's next inspection settles it
for name, visits, want in [(n, cases[n][0], w) for n, w in look.items()] + [
        ("Bocas Grill, inspected again", cases["Bocas Grill, Orlando: 193 days after, and it found less"][0] + later, [])]:
    if [v.insp_no for v in to_look_at(visits)] != want:
        bad.append(f"to look at, {name}: got {[v.insp_no for v in to_look_at(visits)]}, want {want}")
# and the days: two inspections or more, with different counts, on the day the place shows
pair = {"Mars Hot Chicken: the second record was never finished": [3589631, 3590564],
        "INVENTED: the record without a result found more": [1, 2], "OP Fish House & Oyster Bar: the earlier number found more": [3748509, 3788892],
        "La Central Tacos: the later number found more": [3726750, 3762438],
        "Elote 125: three, and the most violations count, not the most serious": [3727193, 3777077, 3777084],
        "The Heron Grill: they found as many, the later number": [3752902, 3777087], "INVENTED: the later number has blank counts": [1, 2]}
for name, (visits, _) in cases.items():
    if [v.insp_no for v in same_day(visits)] != pair.get(name, []):
        bad.append(f"same day, {name}: got {[v.insp_no for v in same_day(visits)]}, want {pair.get(name, [])}")
# And the builder follows it. florida.py is one long script and can't be imported, so its own statements about `judged` and `doubles` are
# run here on the histories above: the loop over the licences, which fills `recs` with each place's routine date and counts, and the two lists.
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "florida.py"), encoding="utf-8").read()
part = [n for n in ast.parse(src).body if any(isinstance(x, ast.Name) and x.id in ("judged", "doubles") for x in ast.walk(n))]
F = pd.DataFrame([{"ltype": "2010", "num": str(i), "lic": f"SEA{i:07}", "name": name, "seats": 0} for i, name in enumerate(cases)])
by_key = {f"2010|{i}": pd.DataFrame([{**v._asdict(), "d": v.date.isoformat(), "cats": ""} for v in visits])
          for i, (visits, _) in enumerate(cases.values()) if visits}
ns = {"o": types.SimpleNamespace(biz=range(len(cases))), "F": F, "by_key": by_key, "current_era": lambda g, name: g, "closures_for": lambda f: [],
      "fine_by": {}, "GRP": {"met": 0, "followup": 1, "closed": 2}, "cols_i": [None] * 15, "latest_routine": latest_routine, "same_day": same_day,
      "to_look_at": to_look_at}
printed = io.StringIO()
try:
    with contextlib.redirect_stdout(printed):
        exec(compile(ast.Module(part, []), "florida.py", "exec"), ns)
    for (name, (_, want)), r in zip(cases.items(), ns["recs"], strict=True):
        got = tuple(r[4:8]) if r[4] else None
        if got != want:
            bad.append(f"florida.py, {name}: got {got}, want {want}")
    first, _, days = printed.getvalue().partition("two routine inspections")
    want = sorted((lic, v.date.isoformat(), str(v.insp_no)) for lic, (visits, _) in zip(F.lic, cases.values()) for v in to_look_at(visits))
    got = sorted(re.findall(r"^ *(SEA\d{7}) .*? (\d{4}-\d\d-\d\d) (\d+) ", first, re.M))
    if got != want:
        bad.append(f"florida.py prints {len(got)} visits to look at, want {len(want)}")
    want = [(lic, latest_routine(visits).insp_no, pair[name]) for lic, (name, (visits, _)) in zip(F.lic, cases.items()) if name in pair]
    got = [(lic, int(n), [int(x) for x in re.findall(r" (\d+): \w+/\w+/\w+ ", of)])
           for lic, n, of in re.findall(r"^ *(SEA\d{7}) .* shown (\d+) (of .*)$", days, re.M)]
    if got != want:
        bad.append(f"florida.py prints these days with two inspections: {got}, want {want}")
except Exception as e:
    bad.append(f"florida.py's loop over the licences doesn't run on the histories: {e!r}")
print("\n".join(f"FAIL {b}" for b in bad) or f"routine.py: {len(cases)} histories and {len(words)} wordings OK, and florida.py takes the same from it")
sys.exit(1 if bad else 0)
