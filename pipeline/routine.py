"""Which of a license's visits is its latest routine inspection: florida.py shows that visit's date and violation counts.

DBPR files callbacks as "Routine - Food" too. A callback usually keeps its inspection's number and takes the next visit number, so the
routine inspection is visit 1. Not always: 61 of the 326,970 first visits since July 2023 are worded as callbacks (22 Dec 2026).

- Most are callbacks filed under a new number. Pho Boca's inspection of 28 September 2026 found 5 high-priority violations; the second
  callback, two days later, has a number of its own and says "visit 1", "Call Back - Complied", 0 violations. Until 2026-12-22.3 eleven
  places showed a callback like that as their latest routine inspection.
- Some are the routine inspection itself, reworded later. Bugatti Bistro's of 1 September 2026 was "Warning Issued" in DBPR's file of
  7 October and "Call Back - Complied" in the file of 12 November, with the same number and the same counts, 195 days after a visit that
  left nothing open. Steak 'n Shake's of 16 September (1 high-priority, 6 basic) came 82 days after a case that was closed, under a
  number from the run DBPR gave out about 1 July for the year's routine inspections; its callback followed the next day. Krystal's in
  Jacksonville of 22 January 2024 found 17 violations; the visit before it, another inspection's callback that day, found 2.

A callback needs something to come back to, and it seldom finds more than the visit before it. So a first visit worded as one is a
callback when it found no more violations than the licence's visit just before it, and that visit left something open or was at most
CALLBACK_DAYS earlier. Otherwise it is the routine inspection. Of the 61 the rule calls 39 callbacks and keeps 22; 1 of the 39 found
violations, 20 of the 22 did.

The rule can err, because the visit before a callback with a new number belongs to another inspection. Of 76,469 callbacks (visit 2 and
later) 313 found more than the visit just before them: 18 of the 74,860 that follow a visit of their own inspection, but 295 of the 1,609
(18%) that follow another's. So there is a known gap: an inspection finds 5/3/1, another case's callback finds nothing, and then a
callback with a new number finds 0/1/0. The rule takes that one for the inspection, and the place shows 0/1/0. None of the 61 is such a
case, and to_look_at lists the next one. Comparing with the most found in the last 75 days would close the gap, but it isn't worth it: of
326,909 ordinary first visits the rule would drop 12,382 if DBPR reworded them as callbacks, and that way it would drop 15,471.
"""
import re

CALLBACK = re.compile(r"call\s*-?\s*back", re.I)   # "Call Back - Complied", "Emergency Order Callback Complied", "Admin. Complaint Callback ..."
CALLBACK_DAYS = 75   # 94% of callbacks (visit 2 and later) come that soon after the visit before; any limit from 61 to 192 judges the 61 alike
# results that leave something for DBPR to come back to (its "Follow-Up Inspection Required" and "Facility Temporarily Closed" groups)
OPEN = {"followup", "closed"}


def _worded(visit):
    return isinstance(visit.disp, str) and bool(CALLBACK.search(visit.disp))


def _found(visit):
    """How many violations a visit found, or None: DBPR leaves the counts of a few visits blank."""
    n = (visit.hp, visit.im, visit.bs)
    return sum(n) if all(x is not None and x == x for x in n) else None


def is_callback(before, visit):
    """Is this first visit a callback? before: the same business's visit just before it (None if there is none); both need .date,
    .disp, .group (DBPR's result group, pipeline/dbpr.py) and the counts .hp, .im and .bs."""
    if before is None or not _worded(visit):
        return False
    now, then = _found(visit), _found(before)
    if now is not None and then is not None and now > then:
        return False
    return before.group in OPEN or (visit.date - before.date).days <= CALLBACK_DAYS


def _latest_day(visits):
    """The routine inspections (first visits, callbacks left out) of the last day that has one."""
    first = [v for i, v in enumerate(visits) if v.itype == "Routine - Food" and v.visit == 1
             and not is_callback(visits[i - 1] if i else None, v)]
    return [v for v in first if v.date == first[-1].date]


def latest_routine(visits):
    """The latest routine inspection among one business's visits (named tuples, oldest first), or None.
    Now and then DBPR has two on one day (60 such days since July 2023). One with a result goes before one without: Mars Hot Chicken's
    of 25 June 2025 ("Warning Issued", 1 high-priority) had a second record that DBPR never finished ("Assigned to Inspector", 0
    violations). After that, take the one that found more violations (Nick, 2026-12-23): OP Fish House & Oyster Bar had 1/5/10 and 1/0/0
    on 20 October 2026. If both found as many, take the later number."""
    day = _latest_day(visits)
    done = [v for v in day if isinstance(v.group, str)] or day
    return max(reversed(done), key=lambda v: -1 if _found(v) is None else _found(v), default=None)


def same_day(visits):
    """The routine inspections of the day that latest_routine takes its pick from, if there are two or more with different counts; else
    none. DBPR's record doesn't say which is the main one, so florida.py prints them for a look by hand."""
    day = _latest_day(visits)
    return day if len({(v.hp, v.im, v.bs) for v in day}) > 1 else []


def to_look_at(visits):
    """The first visits worded as callbacks that are the business's latest routine inspection or came after it: there the rule alone
    decides which date and counts the place shows, and DBPR's record can't prove it right. florida.py prints them for a look by hand."""
    lr = latest_routine(visits)
    return [v for v in visits if v.itype == "Routine - Food" and v.visit == 1 and _worded(v) and (lr is None or v.date >= lr.date)]
