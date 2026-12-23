"""Matching map listings to official license records (used by calibrate.py and florida.py). Adapted from co-eats (from wi-eats)."""
import functools, math, re
from rapidfuzz import fuzz
from common import name_sim, norm_name, _stems, GENERIC, FILLER, real_share, kind_conflict, town_words as all_town_words
from addr import street_key, street_nums, street_compat
from official import same_business, _names as official_names

# ---------------------------------------------------------------- which license, when several fit
# One address often holds several licenses (a restaurant's dining room, banquet room and caterer, a food hall's stalls, a hotel's outlets),
# and a listing can score the same on all of them: the score counts every name a license goes by, its earlier trade names and its licensee's
# legal name too (both licenses of BUBBAS PIZZA LLC at 22414 Panama City Beach Pkwy), and name_sim gives a name with words added 100 and the
# very same name 96 (PELICAN DINER SNACK SHACK over PELICAN DINER). So the licenses within NEAR points of the best one are compared on what
# DBPR says about each of them. Every step looks at one license by itself, and the license number settles the rest: the order of the rows
# never decides, and an unrelated license coming or going changes nothing (on 22 Dec 2026 three more licenses flipped some 26 names).
NEAR = 6
KIND_ORDER = {"restaurant": 0, "nonseating": 1, "park": 2, "catering": 3}
# a room or kitchen that isn't the restaurant itself: BASCOM'S CHOP HOUSE BANQUETS, CASEY'S CORNER COMMISSARY KITCHEN, ULELE ICE CREAM ANCILLARY
BACK = set("BANQUET BANQUETS BALLROOM BALLROOMS CONVENTION COMMISSARY CATERING ANCILLARY AUXILIARY EMPLOYEE EMPLOYEES EMPOYEES SUPPORT PREP "
           "PRODUCTION BASEMENT BOH STORAGE".split())
FLOOR = set("FLOOR FLOORS FL LEVEL LEVELS MAIN GROUND LOWER UPPER FIRST SECOND THIRD MEZZANINE MEZZ 1ST 2ND 3RD 4TH 5TH".split())
NOT_NAME = {"THE", "AND", "OF", "AT", "BY", "INC", "LLC", "CORP", "LTD", "CO"}
EATERY = set("CAFE CAFETERIA RESTAURANT RESTAURANTS RESTAURANTE REST RISTORANTE TRATTORIA HOTEL".split())


def _near_word(x, y):
    return x == y or (len(x) >= 5 and len(y) >= 5 and fuzz.ratio(x, y) >= 85)


def _tokens(s):
    """A name's words, CAFE, RESTAURANT and numbers included: HARD ROCK CAFE isn't HARD ROCK LIVE, PRIME 112 isn't PRIME LOUNGE."""
    s = (s if isinstance(s, str) else "").upper().translate(str.maketrans("ÁÀÂÄÉÈÊËÍÌÎÏÓÒÔÖÚÙÛÜÑÇ", "AAAAEEEEIIIIOOOOUUUUNC"))
    return [w for w in re.findall(r"[A-Z0-9]+", re.sub(r"['’`]", "", s)) if w not in NOT_NAME]


def _telling(w):
    """A word that says which business it is: not BAR, CAFE, HOTEL, BANQUETS or 2ND."""
    return len(w) >= 3 and not (w in GENERIC or w in FILLER or w in EATERY or w in BACK or w in FLOOR)


def license_names(name):
    """A license's Business Name and its parts ("CASINO BEACH BAR & GRILLE/DRIFT", "X DBA Y"), without a part that is a company's name
    ("ARGENTINA GRILL/ TG OF SAWGRASS, INC.")."""
    parts = [p.strip() for p in re.split(r"\s*/\s*|\s+\bd/?b/?a\b\.?\s+|\s+\bAKA\b\s+", name if isinstance(name, str) else "", flags=re.I) if p.strip()]
    trade = [p for p in parts if not re.search(r"\b(?:LLC|L L C|INC|CORP|CORPORATION|LTD|LLP|LP|PLLC)\b\.?\s*$", p, re.I)] or parts
    return list(dict.fromkeys([" ".join(trade), *trade])) if trade else []


@functools.lru_cache(maxsize=None)
def own_name(listing, license_name):
    """A listing's name against a license's own Business Name -> (own, words, all_words, extra). A former trade name or the licensee's name
    doesn't count here.
    own: they are one name: the same letters, or the same first telling word with one name holding all of the other's (SAILS
    RESTAURANTS for "Sails Restaurant", FINNEGAN'S BAR & GRILL for "Finnegan's at Universal Studios", but not BARN AT WICKED WHEEL for "The
    Wicked Wheel"), or one name opening with the whole of the other (DEL MAR for "Del Mar Naples").
    words: how many of the listing's telling words it has. all_words: how many of all its words. extra: how many words of its own it
    adds, floors aside (HARD ROCK CAFE - MAIN: 0)."""
    names = license_names(license_name)
    if not names or not norm_name(listing):
        return False, 0, 0, 0
    k, mine, theirs = norm_name(listing), _tokens(listing), _tokens(names[0])
    floors = any(w in FLOOR for w in theirs)
    shared = [u for u in mine if any(_near_word(u, v) for v in theirs)]
    words, all_words = sum(_telling(u) for u in shared), len(shared)
    extra = sum(w not in FLOOR and w not in EATERY and not (floors and w.isdigit()) and not any(_near_word(w, u) for u in mine) for w in theirs)
    bare = lambda ws: [w for w in ws if w not in FLOOR and w not in BACK and w not in EATERY and not w.isdigit()]
    a, a0 = [w for w in mine if _telling(w)], bare(mine)
    own = False
    for i, name in enumerate(names):
        x = norm_name(name)
        if not x:
            continue
        alike = fuzz.ratio(k.replace(" ", ""), x.replace(" ", ""))
        if alike >= 92:   # the very same name, however it is spaced (PEGLEG PETE'S)
            return True, max(words, len(a)), max(all_words, len(k.split())), 0 if alike == 100 and i == 0 else extra
        t = _tokens(name)
        b, b0 = [w for w in t if _telling(w)], bare(t)
        if a and b and _near_word(a[0], b[0]):
            all_mine = all(any(_near_word(u, v) for v in b) for u in a)
            # a resort's cafeteria isn't each of the resort's restaurants (WESTGATE LAKES-EMPLOYEE CAFETERIA)
            own = own or all_mine or ((BACK.isdisjoint(t) or "RESTAURANT" in t) and (name_sim(k, x) >= 88 or all(any(_near_word(u, v) for v in a) for u in b)))
        elif len(a0) > 1 and len(b0) > 1:
            own = own or a0[:len(b0)] == b0 or b0[:len(a0)] == a0
    return own, words, all_words, extra


def _says(ws, towns):
    """The words that tell a business from the others at its address: no town's name, and two letters are enough if they are initials (JW)."""
    return {w for w in ws if (_telling(w) or len(w) == 2 and w.isalpha() and w not in FILLER) and w not in towns}


def license_order(name, lic_name, kind, active, seats, lic):
    """How good a license is for a place called `name`, from what DBPR says about that license alone -> (tells, before, after).
    before and after are sort keys, best license first; best_license puts the distance between them. In order: its own name is the
    place's; it is current; it isn't named as another business; it isn't a back room; it has the most of the place's telling words; it
    isn't a second shop of that name (BOTTEGA EXPRESS 2 for "Bottega Express"; SERGIO'S RESTAURANT 3 still is "Sergio's Restaurant") |
    a seating license before a non-seating, theme park or catering one; it has the most of the other words; it adds the fewest; it has
    the most seats (the main dining room); the lowest license number. tells: its own name says something about the place."""
    own, words, all_words, extra = own_name(name, lic_name if isinstance(lic_name, str) else "")
    mine, theirs, towns = _tokens(name), _tokens(" ".join(license_names(lic_name)[:1])), all_town_words()
    back = not BACK.isdisjoint(theirs) and BACK.isdisjoint(mine) and "RESTAURANT" not in theirs
    tells = own or not back and any(_near_word(u, v) for u in _says(mine, towns) for v in theirs)
    second = not EATERY & set(mine) & set(theirs) and any(re.fullmatch(r"[2-9]|[1-9]\d|\d{1,2}[A-Z]|I{2,3}|IV", w) for w in theirs if w not in mine)
    return (tells, (not own, not active, not tells and bool(_says(theirs, towns)), back, -words, second),
            (KIND_ORDER.get(kind, 9), -all_words, extra, -int(seats or 0), lic[3:], lic))


def _other_business(words, lic_name, towns):
    """Does a license's own name say another business's name (UDON DADELAND, for "Le Macaron, Dadeland Mall")? Not if it is the hotel's."""
    theirs = _tokens(" ".join(license_names(lic_name)[:1]))
    return theirs[-1:] != ["HOTEL"] and any(_telling(v) and v not in towns and not any(_near_word(u, v) for u in words) for v in theirs)


def best_license(name, cands, R):
    """The license a listing takes among its candidates [(score, score without the 96-or-100 quirk, row of R)], or None. Order: license_order,
    with the nearest (within a point, some 20 m) in between.
    Only a license whose own name is the listing's can win from below the top score: within NEAR points of it, or, when name_sim rates the
    name low (COLUMBIA RESTAURANT OF ST AUG for "Columbia Restaurant"), if it has more of the listing's words than any other of that name.
    When several licenses tie and none has the listing's name, it takes none, and each license keeps its own name, if the best of them
    - has no word of the listing's (a town's name isn't one): the only link is the company that holds them all. Before, "HMS Host" stood for
      an airport's Tacos Locos and "Pure Green" for a mall's Five Guys. Only a venue that is itself the licensee (EATALY MIAMI, TAMPA BAY DOWNS)
      still takes one, a license that isn't named as a business of its own if there is one (MARKET-BOH-3RD FLOOR, not PASTAIO);
    - or is named as another business, and the others have the words it shares too: they are the mall's or the resort's (UDON DADELAND, for
      "Le Macaron, Dadeland Mall")."""
    top = max(c[0] for c in cands)
    rows, lower = [], []
    for score, place, same, j in cands:
        tells, before, after = license_order(name, R["name"].iat[j], R["kind"].iat[j], R["active"].iat[j], R["seats"].iat[j], R["lic"].iat[j])
        own = not before[0]
        if own and score >= top - NEAR or score > top - 1e-6:
            rows.append((before, after, 100 + place if same else score, tells, j))
        elif own and 100 + place >= top - NEAR:
            lower.append((before, after, 100 + place, tells, j))
    fit = lambda r: (r[0][4], r[1][1], r[1][2])   # (-words, -all_words, extra)
    mine = [fit(r) for r in rows if not r[0][0]]
    rows += [r for r in lower if (all(all(x <= y for x, y in zip(fit(r), m)) and fit(r) != m for m in mine) if mine else fit(r)[2] == 0)]
    first = min(r[0] for r in rows)
    if len(rows) > 1 and first[0] and not first[4]:
        # the best has no word of the listing's: first the one inspectors used to write down under such a word (MAIN KITCHEN & PASTRY &
        # TERRACE, since renamed ... & PRIMROSE, for "Terrace Restaurant Woodfield Country Club")
        ours = [w for w in _tokens(name) if _telling(w)]
        said = lambda names: {u for u in ours if any(_near_word(u, v) for n in names if isinstance(n, str) for v in _tokens(n))}
        rows = [((r[0][0], -len(said(R["dbas"].iat[r[4]] or []) - said([R["name"].iat[r[4]]])), *r[0][1:]), *r[1:]) for r in rows]
        first = min(r[0] for r in rows)
    best = [r for r in rows if r[0] == first]
    near = max(r[2] for r in best) - 1
    _, _, _, tells, j = min((r for r in best if r[2] >= near), key=lambda r: r[1])
    if len(rows) > 1 and first[0]:
        words, towns = _tokens(name), all_town_words()
        if tells and _other_business(words, R["name"].iat[j], towns):
            has = lambda names: {u for u in words if any(_near_word(u, v) for n in names for v in _tokens(n))}
            here = has(license_names(R["name"].iat[j])[:1])
            tells = not any(here <= has([R["name"].iat[r[4]], *R["keys"].iat[r[4]]]) for r in rows
                            if r[4] != j and not own_name(R["name"].iat[r[4]], R["name"].iat[j])[0])
        mine = _says(words, towns)
        if not tells and (not mine or mine != _says(_tokens(" ".join(official_names(R["legal"].iat[j]))), towns)):
            return None
    return j


def _close_words(a, b):
    """A distinctive word in common, allowing a spelling slip ("HIMAL CHULI" / "HIMALI CHULO")."""
    return any(x == y or (len(x) >= 5 and len(y) >= 5 and fuzz.ratio(x, y) >= 85) for x in a for y in b)


# what a place serves, or which corner of a hotel it is, beyond GENERIC (put there, BAGEL would stop counting at the same address too: "Bagel
# King Jr" would lose BAGEL KING BAKERY)
PLAIN = set("""BAGEL BAGELS POOL POOLSIDE TIKI ROOFTOP LOBBY TERRACE GARDEN GOLF TENNIS BEER WINE COCKTAIL ESPRESSO BREAKFAST BRUNCH WAFFLE
WAFFLES PANCAKE PANCAKES SMOOTHIE SMOOTHIES GELATO YOGURT DESSERT DESSERTS CAKE CAKES COOKIE COOKIES CREPE CREPES BREAD SUB HOAGIE HOAGIES
WING GYRO KEBAB KABOB SALAD SALADS SOUP SOUPS RAMEN POKE HIBACHI TERIYAKI CURRY ROTI JERK SOUL EMPANADA EMPANADAS AREPA AREPAS TAPAS VEGAN
HALAL KOSHER GREEK AMERICAN JAMAICAN HAITIAN PERUVIAN COLOMBIAN VENEZUELAN BRAZILIAN SPANISH JAPANESE KOREAN VIETNAMESE MEDITERRANEAN TURKISH
FRENCH IRISH""".split())


def _plain(k):
    """A name of a word or two that don't say whose place it is: BAGELS (BAGELS & CO), POOL BAR."""
    ws = _tokens(k)
    return len(ws) <= 2 and not any(_telling(w) and w not in PLAIN and not w.isdigit() for w in ws)


def official_match(L, R, town_words=frozenset(), street_col="street"):
    """L: listings with name, k (name key), street, lat, lon. R: official records with keys, name, kind, lic, active, seats, street, addr, lat, lon.
    Returns ({listing index: official index}, {listings tied between licenses that say nothing about them: see best_license}). A match needs
    the same business name nearby, or the same street address with a distinctive (non-generic, non-town) name word in common. A plain name
    more than 60 m away at another address isn't enough: Boston Bagel Cafe isn't the BAGELS & CO across the road, nor Splash Pool Bar the next
    hotel's POOL BAR ("First Wok Chinese Restaurant" is FIRST WOK). Each listing takes its own best license; several listings on one license are
    sorted out later (florida.py, duplicate listings)."""
    by_num, grid = {}, {}
    for j, (a, st) in enumerate(zip(R.addr, R.street)):
        for n in street_nums(a):
            if st:
                by_num.setdefault(n, []).append(j)
    for j, (la, lo) in enumerate(zip(R.lat, R.lon)):
        if la == la and lo == lo:
            grid.setdefault((round(la / 0.0015), round(lo / 0.002)), []).append(j)
    rstems = [set().union(*[(_stems(k) - GENERIC - town_words) for k in ks]) if ks else set() for ks in R["keys"]]
    rnums = [street_nums(a) for a in R.addr]
    out, tied = {}, set()
    for i, (k, street, la, lo) in enumerate(zip(L.k, L[street_col], L.lat, L.lon)):
        if not k:
            continue
        _, st = street_key(street)
        nums = street_nums(street)
        cand = set()
        for n in nums:
            cand.update(j for j in by_num.get(n, []) if street_compat(st, R.street.iat[j]))
        if la == la:
            gy, gx = round(la / 0.0015), round(lo / 0.002)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    cand.update(grid.get((gy + dy, gx + dx), []))
        mine, plain = _stems(k) - GENERIC - town_words, _plain(k)
        cands = []
        for j in cand:
            same_addr = bool(st and street_compat(R.street.iat[j], st) and nums & rnums[j])
            rl, ro = R.lat.iat[j], R.lon.iat[j]
            dist = math.hypot((rl - la) * 111000, (ro - lo) * 99000) if (rl == rl and la == la) else (40 if same_addr else 9999)
            names = R["keys"].iat[j]
            if not same_addr and dist > 60 and not plain:
                names = [x for x in names if not _plain(x) or " " in x and k.startswith(x + " ") or own_name(L["name"].iat[i], x)[0]]
            s = max((name_sim(k, x) for x in names), default=0)
            shared = (real_share(mine, rstems[j]) or _close_words(mine - all_town_words(), rstems[j] - all_town_words())) and \
                not all(kind_conflict(k, rk) for rk in R["keys"].iat[j])
            if same_addr and rl == rl and la == la and dist > 2000:
                same_addr = False
            # and the names must be one business (official.same_business): at a shared address, "Thai Orchid" is not WHIT'S FROZEN CUSTARD
            if ((same_addr and (s >= 75 or shared)) or (dist <= 150 and s >= 88) or (dist <= 60 and s >= 80 and shared)) \
                    and any(same_business(k, rk) for rk in R["keys"].iat[j]):
                same = any(fuzz.ratio(k.replace(" ", ""), rk.replace(" ", "")) >= 92 for rk in R["keys"].iat[j])
                place = (15 if same_addr else 0) - dist / 20
                cands.append((s + place, place, same, j))
        if cands:
            j = best_license(L["name"].iat[i], cands, R)
            if j is None:
                tied.add(i)
            else:
                out[i] = j
    return out, tied
