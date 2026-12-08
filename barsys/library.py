"""Built-in drink library, party themes, and the station planner.

Amounts are for a Regular drink, in ml. Anything fizzy or fiddly (soda, bitters,
mint, garnishes) is in `extra` and added by hand: fizz goes flat sitting in a
station, and it keeps the six stations for things the machine pours well.
"""

from __future__ import annotations

from itertools import combinations

PINK, SUN, LIME, SKY, TANG, GRAPE, RED, AQUA, LEAF, BLUSH = (
    "#ff4f8b", "#ffd23f", "#3ddc97", "#3ec1ff", "#ff8c42", "#b98cff", "#ff6b6b", "#7ee8fa", "#c6e377", "#f9a8d4")


def d(id, name, color, desc, ings, extra="", zero=False):
    return {"id": id, "name": name, "color": color, "description": desc,
            "ingredients": [{"ingredient": i, "ml": ml} for i, ml in ings], "extra": extra, "zero_proof": zero}


DRINKS = [
    # --- tequila ---
    d("margarita", "Margarita", LEAF, "Bright, tart and a little salty.",
      [("Tequila", 50), ("Triple Sec", 20), ("Lime Juice", 25)], "Salt the rim if you like."),
    d("tommys-margarita", "Tommy's Margarita", LIME, "The clean, agave-forward margarita.",
      [("Tequila", 60), ("Lime Juice", 30), ("Agave Syrup", 15)]),
    d("spicy-margarita", "Spicy Margarita", RED, "A margarita with a kick.",
      [("Tequila", 50), ("Triple Sec", 15), ("Lime Juice", 25), ("Agave Syrup", 10)], "Muddle a slice or two of jalapeño in the glass first."),
    d("paloma", "Paloma", BLUSH, "Grapefruit and tequila, Mexico's favourite.",
      [("Tequila", 50), ("Grapefruit Juice", 60), ("Lime Juice", 15), ("Agave Syrup", 10)], "Top with soda water."),
    d("tequila-sunrise", "Tequila Sunrise", TANG, "Orange fading into red.",
      [("Tequila", 45), ("Orange Juice", 100)], "Slowly pour a little grenadine down the side so it sinks."),
    d("ranch-water", "Ranch Water", AQUA, "Tequila, lime and lots of bubbles.",
      [("Tequila", 60), ("Lime Juice", 20)], "Top with sparkling mineral water."),
    d("mexican-mule", "Mexican Mule", SUN, "A mule with tequila.",
      [("Tequila", 50), ("Lime Juice", 15)], "Top with ginger beer."),
    # --- rum / tiki ---
    d("daiquiri", "Daiquiri", SUN, "Rum, lime and sugar. Simple and perfect.",
      [("White Rum", 60), ("Lime Juice", 25), ("Simple Syrup", 15)]),
    d("mai-tai", "Mai Tai", TANG, "The tiki classic: two rums, lime and almond.",
      [("Dark Rum", 30), ("White Rum", 30), ("Lime Juice", 25), ("Triple Sec", 15), ("Orgeat", 15)], "Garnish with mint."),
    d("pina-colada", "Piña Colada", SUN, "Pineapple and coconut. Holiday in a glass.",
      [("White Rum", 50), ("Pineapple Juice", 90), ("Cream of Coconut", 30)]),
    d("painkiller", "Painkiller", TANG, "Dark rum, pineapple, orange and coconut.",
      [("Dark Rum", 60), ("Pineapple Juice", 120), ("Orange Juice", 30), ("Cream of Coconut", 30)], "Grate nutmeg on top."),
    d("rum-punch", "Rum Punch", RED, "Fruity, strong and made for a crowd.",
      [("Dark Rum", 45), ("Orange Juice", 60), ("Pineapple Juice", 60), ("Lime Juice", 15)], "Add a splash of grenadine."),
    d("hurricane", "Hurricane", RED, "New Orleans' passion fruit party drink.",
      [("White Rum", 45), ("Dark Rum", 45), ("Passion Fruit Juice", 45), ("Orange Juice", 30), ("Lime Juice", 15)], "Add a splash of grenadine."),
    d("blue-hawaiian", "Blue Hawaiian", SKY, "Bright blue pineapple and coconut.",
      [("White Rum", 45), ("Blue Curacao", 20), ("Pineapple Juice", 60), ("Cream of Coconut", 25)]),
    d("jungle-bird", "Jungle Bird", PINK, "Rum and pineapple with a bitter edge.",
      [("Dark Rum", 45), ("Campari", 20), ("Pineapple Juice", 45), ("Lime Juice", 15), ("Simple Syrup", 15)]),
    d("planters-punch", "Planter's Punch", RED, "Dark rum, lime and a splash of red.",
      [("Dark Rum", 45), ("Orange Juice", 45), ("Pineapple Juice", 45), ("Lime Juice", 15)], "Add a splash of grenadine and a dash of bitters."),
    d("dark-n-stormy", "Dark 'n' Stormy", GRAPE, "Dark rum and spicy ginger.",
      [("Dark Rum", 60), ("Lime Juice", 10)], "Top with ginger beer."),
    d("cuba-libre", "Cuba Libre", GRAPE, "Rum and cola with a squeeze of lime.",
      [("White Rum", 50), ("Lime Juice", 10)], "Top with cola."),
    # --- vodka ---
    d("cosmopolitan", "Cosmopolitan", PINK, "Pink, tart and very nineties.",
      [("Vodka", 40), ("Triple Sec", 15), ("Cranberry Juice", 30), ("Lime Juice", 15)]),
    d("screwdriver", "Screwdriver", TANG, "Vodka and orange juice.",
      [("Vodka", 45), ("Orange Juice", 120)]),
    d("cape-codder", "Cape Codder", RED, "Vodka and cranberry.",
      [("Vodka", 45), ("Cranberry Juice", 120)], "Squeeze in a lime wedge."),
    d("sea-breeze", "Sea Breeze", BLUSH, "Cranberry and grapefruit.",
      [("Vodka", 45), ("Cranberry Juice", 90), ("Grapefruit Juice", 30)]),
    d("bay-breeze", "Bay Breeze", PINK, "Cranberry and pineapple.",
      [("Vodka", 45), ("Cranberry Juice", 60), ("Pineapple Juice", 60)]),
    d("madras", "Madras", TANG, "Cranberry and orange.",
      [("Vodka", 45), ("Cranberry Juice", 75), ("Orange Juice", 45)]),
    d("greyhound", "Greyhound", BLUSH, "Vodka and grapefruit.",
      [("Vodka", 45), ("Grapefruit Juice", 120)]),
    d("sex-on-the-beach", "Sex on the Beach", TANG, "Peach, orange and cranberry.",
      [("Vodka", 40), ("Peach Schnapps", 20), ("Orange Juice", 60), ("Cranberry Juice", 60)]),
    d("woo-woo", "Woo Woo", PINK, "Peach and cranberry.",
      [("Vodka", 40), ("Peach Schnapps", 20), ("Cranberry Juice", 90)]),
    d("lemon-drop", "Lemon Drop", SUN, "Sweet-sour lemon candy.",
      [("Vodka", 45), ("Triple Sec", 15), ("Lemon Juice", 25), ("Simple Syrup", 10)], "Sugar the rim if you like."),
    d("kamikaze", "Kamikaze", LIME, "Vodka, orange liqueur and lime.",
      [("Vodka", 40), ("Triple Sec", 20), ("Lime Juice", 20)]),
    d("moscow-mule", "Moscow Mule", SUN, "Vodka, lime and ginger.",
      [("Vodka", 50), ("Lime Juice", 15)], "Top with ginger beer."),
    d("bloody-mary", "Bloody Mary", RED, "The brunch classic.",
      [("Vodka", 45), ("Tomato Juice", 120), ("Lemon Juice", 15)],
      "Add a dash of Worcestershire and hot sauce, salt and pepper, and a celery stick."),
    # --- gin ---
    d("gimlet", "Gimlet", LEAF, "Gin and lime, sharp and cold.",
      [("Gin", 60), ("Lime Juice", 20), ("Simple Syrup", 15)]),
    d("white-lady", "White Lady", AQUA, "Gin, orange liqueur and lemon.",
      [("Gin", 50), ("Triple Sec", 20), ("Lemon Juice", 20)]),
    d("gin-rickey", "Gin Rickey", LIME, "Gin and lime, tall and fizzy.",
      [("Gin", 50), ("Lime Juice", 15)], "Top with soda water."),
    d("bees-knees", "Bee's Knees", SUN, "Gin, lemon and honey.",
      [("Gin", 60), ("Lemon Juice", 20), ("Honey Syrup", 20)]),
    d("tom-collins", "Tom Collins", AQUA, "Tall, lemony and fizzy.",
      [("Gin", 50), ("Lemon Juice", 25), ("Simple Syrup", 15)], "Top with soda water."),
    d("southside", "Southside", LIME, "Gin, lime and mint.",
      [("Gin", 60), ("Lime Juice", 25), ("Simple Syrup", 15)], "Muddle a few mint leaves in the glass first."),
    d("french-75", "French 75", SUN, "Gin and lemon topped with bubbles.",
      [("Gin", 30), ("Lemon Juice", 15), ("Simple Syrup", 10)], "Top with prosecco or champagne."),
    d("clover-club", "Clover Club", PINK, "Gin, lemon and raspberry.",
      [("Gin", 50), ("Lemon Juice", 20), ("Raspberry Syrup", 15)]),
    d("negroni", "Negroni", RED, "Equal parts gin, Campari and vermouth.",
      [("Gin", 30), ("Campari", 30), ("Sweet Vermouth", 30)], "Stir with ice and add an orange peel."),
    d("gin-and-tonic", "Gin & Tonic", AQUA, "The classic highball.",
      [("Gin", 50)], "Top with tonic water and a lime wedge."),
    d("salty-dog", "Salty Dog", BLUSH, "Grapefruit and vodka with a salted rim.",
      [("Vodka", 45), ("Grapefruit Juice", 120)], "Salt the rim. Also great with gin."),
    # --- whiskey ---
    d("whiskey-sour", "Whiskey Sour", SUN, "Bourbon, lemon and sugar.",
      [("Bourbon", 60), ("Lemon Juice", 25), ("Simple Syrup", 20)], "Optional: shake with an egg white for foam."),
    d("old-fashioned", "Old Fashioned", TANG, "Bourbon, a little sugar, bitters.",
      [("Bourbon", 60), ("Simple Syrup", 8)], "Add 2 dashes of bitters, stir with ice, add an orange peel."),
    d("manhattan", "Manhattan", RED, "Whiskey and sweet vermouth, stirred.",
      [("Bourbon", 60), ("Sweet Vermouth", 30)], "Add 2 dashes of bitters, stir with ice, add a cherry."),
    d("gold-rush", "Gold Rush", SUN, "Bourbon, lemon and honey.",
      [("Bourbon", 60), ("Lemon Juice", 25), ("Honey Syrup", 20)]),
    d("brown-derby", "Brown Derby", TANG, "Bourbon, grapefruit and honey.",
      [("Bourbon", 45), ("Grapefruit Juice", 30), ("Honey Syrup", 15)]),
    d("boulevardier", "Boulevardier", RED, "A Negroni made with bourbon.",
      [("Bourbon", 40), ("Campari", 25), ("Sweet Vermouth", 25)], "Stir with ice and add an orange peel."),
    d("whiskey-smash", "Whiskey Smash", LEAF, "Bourbon, lemon and mint.",
      [("Bourbon", 60), ("Lemon Juice", 20), ("Simple Syrup", 15)], "Muddle mint and a lemon wedge in the glass first."),
    d("kentucky-mule", "Kentucky Mule", SUN, "The bourbon mule.",
      [("Bourbon", 50)], "Squeeze in a lime wedge and top with ginger beer."),
    d("whiskey-ginger", "Whiskey Ginger", SUN, "Easy-drinking highball.",
      [("Bourbon", 50)], "Top with ginger ale and a lime wedge."),
    d("penicillin", "Penicillin", SUN, "Scotch, lemon, honey and ginger.",
      [("Scotch", 60), ("Lemon Juice", 20), ("Honey Syrup", 10), ("Ginger Syrup", 10)]),
    d("ward-8", "Ward 8", RED, "Rye, citrus and grenadine.",
      [("Rye Whiskey", 60), ("Lemon Juice", 20), ("Orange Juice", 20), ("Grenadine", 10)]),
    d("sidecar", "Sidecar", TANG, "Cognac, orange liqueur and lemon.",
      [("Cognac", 50), ("Triple Sec", 20), ("Lemon Juice", 20)], "Sugar the rim if you like."),
    # --- coffee & dessert ---
    d("espresso-martini", "Espresso Martini", GRAPE, "Coffee, vodka and a little sweetness.",
      [("Vodka", 50), ("Coffee Liqueur", 20), ("Cold Brew Coffee", 30), ("Simple Syrup", 10)]),
    d("white-russian", "White Russian", BLUSH, "Vodka, coffee liqueur and cream.",
      [("Vodka", 50), ("Coffee Liqueur", 20), ("Cream", 30)]),
    d("black-russian", "Black Russian", GRAPE, "Vodka and coffee liqueur.",
      [("Vodka", 50), ("Coffee Liqueur", 20)]),
    d("mudslide", "Mudslide", GRAPE, "Coffee, Irish cream and cream.",
      [("Vodka", 30), ("Coffee Liqueur", 30), ("Baileys", 30), ("Cream", 30)]),
    d("amaretto-sour", "Amaretto Sour", TANG, "Sweet almond and lemon.",
      [("Amaretto", 45), ("Lemon Juice", 25), ("Simple Syrup", 10)]),
    d("godfather", "Godfather", TANG, "Scotch and amaretto.",
      [("Scotch", 45), ("Amaretto", 20)]),
    d("irish-iced-coffee", "Irish Iced Coffee", GRAPE, "Cold brew with Irish cream.",
      [("Baileys", 45), ("Cold Brew Coffee", 120)]),
    # --- brunch ---
    d("mimosa", "Mimosa", SUN, "Orange juice and bubbles.",
      [("Orange Juice", 75)], "Top with prosecco or champagne."),
    # --- zero proof ---
    d("virgin-colada", "Virgin Colada", SUN, "Pineapple and coconut, no rum.",
      [("Pineapple Juice", 120), ("Cream of Coconut", 40), ("Lime Juice", 10)], zero=True),
    d("shirley-temple", "Shirley Temple", PINK, "Fizzy, sweet and cherry red.",
      [("Lime Juice", 10)], "Add a splash of grenadine, top with ginger ale or lemon-lime soda and add a cherry.", zero=True),
    d("sunrise-cooler", "Sunrise Cooler", TANG, "Orange juice and grenadine.",
      [("Orange Juice", 150)], "Slowly pour a little grenadine down the side so it sinks.", zero=True),
    d("cranberry-fizz", "Cranberry Fizz", RED, "Tart cranberry with bubbles.",
      [("Cranberry Juice", 90), ("Lime Juice", 15), ("Simple Syrup", 10)], "Top with soda water.", zero=True),
    d("tropical-punch", "Tropical Punch", TANG, "Orange, pineapple and cranberry.",
      [("Orange Juice", 60), ("Pineapple Juice", 60), ("Cranberry Juice", 45)], "Add a splash of grenadine.", zero=True),
    d("nojito", "Nojito", LIME, "A mojito without the rum.",
      [("Lime Juice", 30), ("Simple Syrup", 20)], "Muddle mint in the glass first, then top with soda water.", zero=True),
    d("fresh-limeade", "Fresh Limeade", LIME, "Made to order.",
      [("Lime Juice", 35), ("Simple Syrup", 30)], "Top with cold water or soda water.", zero=True),
]

BY_ID = {x["id"]: x for x in DRINKS}

# The first two drinks of each theme count a little extra when choosing stations.
THEMES = [
    {"id": "party", "name": "Crowd pleasers", "color": PINK, "tagline": "Easy favourites everyone knows",
     "drinks": ["margarita", "cosmopolitan", "screwdriver", "cape-codder", "madras", "kamikaze", "tequila-sunrise",
                "moscow-mule", "mexican-mule", "sex-on-the-beach", "bay-breeze"]},
    {"id": "margarita", "name": "Margarita night", "color": LEAF, "tagline": "Tequila, lime and friends",
     "drinks": ["margarita", "tommys-margarita", "spicy-margarita", "paloma", "ranch-water", "mexican-mule", "tequila-sunrise"]},
    {"id": "tiki", "name": "Tiki & tropical", "color": SUN, "tagline": "Rum, pineapple and paper umbrellas",
     "drinks": ["pina-colada", "painkiller", "rum-punch", "planters-punch", "dark-n-stormy", "cuba-libre", "mai-tai",
                "blue-hawaiian"]},
    {"id": "classics", "name": "Cocktail classics", "color": TANG, "tagline": "The sours every bar should make",
     "drinks": ["gimlet", "lemon-drop", "tom-collins", "white-lady", "kamikaze", "french-75", "southside", "gin-rickey",
                "cosmopolitan", "margarita"]},
    {"id": "vodka", "name": "Vodka bar", "color": SKY, "tagline": "Juicy, simple and quick",
     "drinks": ["screwdriver", "cape-codder", "sea-breeze", "bay-breeze", "madras", "greyhound", "salty-dog", "moscow-mule",
                "cosmopolitan", "sex-on-the-beach"]},
    {"id": "gin", "name": "Gin garden", "color": LIME, "tagline": "Bright, herbal and fizzy",
     "drinks": ["gimlet", "bees-knees", "tom-collins", "southside", "french-75", "gin-rickey", "white-lady", "gin-and-tonic",
                "negroni", "clover-club"]},
    {"id": "whiskey", "name": "Whiskey lounge", "color": TANG, "tagline": "Sours, stirred drinks and highballs",
     "drinks": ["whiskey-sour", "old-fashioned", "gold-rush", "manhattan", "boulevardier", "whiskey-smash", "whiskey-ginger",
                "kentucky-mule", "brown-derby", "penicillin"]},
    {"id": "coffee", "name": "Coffee & dessert", "color": GRAPE, "tagline": "After-dinner sippers",
     "drinks": ["espresso-martini", "white-russian", "black-russian", "mudslide", "irish-iced-coffee", "amaretto-sour"]},
    {"id": "brunch", "name": "Brunch", "color": BLUSH, "tagline": "Juice, bubbles and a Bloody Mary",
     "drinks": ["bloody-mary", "mimosa", "screwdriver", "greyhound", "salty-dog", "sea-breeze", "madras", "espresso-martini"]},
    {"id": "zero", "name": "Zero proof", "color": AQUA, "tagline": "All the fun, none of the booze",
     "drinks": ["virgin-colada", "shirley-temple", "sunrise-cooler", "cranberry-fizz", "tropical-punch", "nojito",
                "fresh-limeade"]},
]
THEME_BY_ID = {t["id"]: t for t in THEMES}


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def theme_weights(n: int) -> list[float]:
    return [1.25 if k < 2 else 1.0 for k in range(n)]


def plan(drinks: list[dict], weights: list[float], current: dict[str, str], slots: list[str]) -> dict:
    """Pick at most len(slots) ingredients that make the most (weighted) drinks.

    Ties go to the choice that keeps more of what's already loaded, so fewer
    stations need emptying. Returns the chosen station layout and coverage.
    """
    names: dict[str, str] = {}
    for dr in drinks:
        for i in dr["ingredients"]:
            names.setdefault(_norm(i["ingredient"]), i["ingredient"])
    ings = list(names)
    loaded = {_norm(v): k for k, v in current.items() if v}
    n_slots = len(slots)

    # drinks that can never fit are ignored when choosing
    need = [{_norm(i["ingredient"]) for i in dr["ingredients"]} for dr in drinks]
    usable = [k for k, s in enumerate(need) if len(s) <= n_slots]

    # keep the search small: the most useful ingredients first
    def usefulness(ing):
        return sum(weights[k] / len(need[k]) for k in usable if ing in need[k]) + (0.01 if ing in loaded else 0)
    cand = sorted({x for k in usable for x in need[k]}, key=usefulness, reverse=True)[:18]
    idx = {x: b for b, x in enumerate(cand)}
    masks = []
    for k in usable:
        if need[k] <= set(cand):
            m = 0
            for x in need[k]:
                m |= 1 << idx[x]
            masks.append((m, weights[k]))
    loaded_mask = sum(1 << idx[x] for x in cand if x in loaded)

    best, best_key = 0, (-1.0, -1)
    for combo in combinations(range(len(cand)), min(n_slots, len(cand))):
        cm = 0
        for b in combo:
            cm |= 1 << b
        score = sum(w for m, w in masks if m & ~cm == 0)
        key = (score, bin(cm & loaded_mask).count("1"))
        if key > best_key:
            best_key, best = key, cm
    chosen = [cand[b] for b in range(len(cand)) if best >> b & 1]
    # an ingredient no chosen drink uses is dead weight: drop it so that slot keeps what's loaded
    made = [k for k in range(len(drinks)) if need[k] <= set(chosen)]
    used = set().union(*(need[k] for k in made)) if made else set()
    chosen = [c for c in chosen if c in used]

    # stations: keep what's already there, put new things in empty stations first
    layout = {s: None for s in slots}
    for c in chosen:
        if c in loaded and loaded[c] in layout:
            layout[loaded[c]] = {"ingredient": current[loaded[c]], "status": "keep"}
    free = [s for s in slots if layout[s] is None]
    free.sort(key=lambda s: (bool(current.get(s)), s))  # empty first
    for c in [c for c in chosen if c not in loaded]:
        s = free.pop(0)
        layout[s] = {"ingredient": names[c], "status": "new", "was": current.get(s) or ""}
    for s in free:  # untouched
        layout[s] = {"ingredient": current.get(s) or "", "status": "keep" if current.get(s) else "empty"}

    have = {_norm(v["ingredient"]) for v in layout.values() if v["ingredient"]}
    result = []
    for dr in drinks:
        miss = [i["ingredient"] for i in dr["ingredients"] if _norm(i["ingredient"]) not in have]
        result.append({"id": dr["id"], "name": dr["name"], "color": dr["color"], "missing": miss})
    return {"stations": layout, "drinks": result,
            "covered": sum(1 for r in result if not r["missing"]), "total": len(result),
            "swaps": sum(1 for v in layout.values() if v["status"] == "new" and v.get("was"))}


# ---- by-hand ingredients ---------------------------------------------------------------
# The machine always pours into the 360's mixer cup, which stirs the drink itself. Ice can't go in
# that cup, so it goes in the serving glass: rocks/tall = glass full of ice; up = chilled glass,
# served without ice; none = no ice at all. (shaken/stirred below both mean "up".)
SERVE = {
    "margarita": "rocks", "tommys-margarita": "rocks", "spicy-margarita": "rocks", "paloma": "tall", "tequila-sunrise": "tall",
    "ranch-water": "tall", "mexican-mule": "tall", "daiquiri": "shaken", "mai-tai": "rocks", "pina-colada": "tall",
    "painkiller": "rocks", "rum-punch": "tall", "hurricane": "tall", "blue-hawaiian": "tall", "jungle-bird": "rocks",
    "planters-punch": "tall", "dark-n-stormy": "tall", "cuba-libre": "tall", "cosmopolitan": "shaken", "screwdriver": "tall",
    "cape-codder": "tall", "sea-breeze": "tall", "bay-breeze": "tall", "madras": "tall", "greyhound": "tall",
    "sex-on-the-beach": "tall", "woo-woo": "tall", "lemon-drop": "shaken", "kamikaze": "shaken", "moscow-mule": "tall",
    "bloody-mary": "tall", "gimlet": "shaken", "white-lady": "shaken", "gin-rickey": "tall", "bees-knees": "shaken",
    "tom-collins": "tall", "southside": "rocks", "french-75": "shaken", "clover-club": "shaken", "negroni": "rocks",
    "gin-and-tonic": "tall", "salty-dog": "tall", "whiskey-sour": "shaken", "old-fashioned": "rocks", "manhattan": "stirred",
    "gold-rush": "rocks", "brown-derby": "shaken", "boulevardier": "rocks", "whiskey-smash": "rocks", "kentucky-mule": "tall",
    "whiskey-ginger": "tall", "penicillin": "rocks", "ward-8": "shaken", "sidecar": "shaken", "espresso-martini": "shaken",
    "white-russian": "rocks", "black-russian": "rocks", "mudslide": "rocks", "amaretto-sour": "rocks", "godfather": "rocks",
    "irish-iced-coffee": "tall", "mimosa": "none", "virgin-colada": "tall", "shirley-temple": "tall", "sunrise-cooler": "tall",
    "cranberry-fizz": "tall", "tropical-punch": "tall", "nojito": "tall", "fresh-limeade": "tall",
}

ICE = {
    "rocks": [("Ice", "Fill your glass while it mixes", "before")],
    "tall": [("Ice", "Fill a tall glass while it mixes", "before")],
    "shaken": [("Ice", "Chill your glass with ice and water while it mixes; tip it out before pouring", "before")],
    "stirred": [("Ice", "Chill your glass with ice and water while it mixes; tip it out before pouring", "before")],
    "none": [],
}

B, A = "before", "after"
LW, LWH, OS, OP, CH = ("Lime wedge", "Garnish", A), ("Lime wheel", "Garnish", A), ("Orange slice", "Garnish", A), \
    ("Orange peel", "Twist over the drink and drop it in", A), ("Cherry", "Garnish", A)
TOP = lambda what: (what, "Top up", A)  # noqa: E731
GREN_SINK = ("Grenadine", "About 15 ml, poured slowly down the side so it sinks", A)
GREN = ("Grenadine", "A splash", A)

HAND = {
    "margarita": [("Salt", "Rim the glass (optional)", B), LW],
    "tommys-margarita": [LW],
    "spicy-margarita": [("Jalapeño", "Muddle 1–2 slices in the glass", B), LW],
    "paloma": [("Salt", "Rim the glass (optional)", B), TOP("Soda water"), ("Grapefruit wedge", "Garnish", A)],
    "tequila-sunrise": [GREN_SINK, OS],
    "ranch-water": [TOP("Sparkling mineral water"), LW],
    "mexican-mule": [TOP("Ginger beer"), LW],
    "daiquiri": [LWH],
    "mai-tai": [("Mint sprig", "Garnish", A)],
    "pina-colada": [("Pineapple wedge", "Garnish", A)],
    "painkiller": [("Nutmeg", "Grate a little on top", A)],
    "rum-punch": [GREN, OS],
    "hurricane": [GREN, OS],
    "blue-hawaiian": [("Pineapple wedge", "Garnish", A)],
    "jungle-bird": [("Pineapple wedge", "Garnish", A)],
    "planters-punch": [GREN, ("Bitters", "A dash", A), OS],
    "dark-n-stormy": [TOP("Ginger beer"), LW],
    "cuba-libre": [TOP("Cola"), LW],
    "cosmopolitan": [OP],
    "screwdriver": [OS],
    "cape-codder": [LW], "sea-breeze": [LW], "bay-breeze": [LW], "madras": [LW], "greyhound": [],
    "sex-on-the-beach": [OS], "woo-woo": [LW],
    "lemon-drop": [("Sugar", "Rim the glass (optional)", B), ("Lemon twist", "Garnish", A)],
    "kamikaze": [LW],
    "moscow-mule": [TOP("Ginger beer"), LW],
    "bloody-mary": [("Worcestershire sauce", "A dash", A), ("Hot sauce", "A dash, to taste", A),
                    ("Salt and pepper", "A pinch", A), ("Celery stick", "Garnish", A)],
    "gimlet": [LWH],
    "white-lady": [("Lemon twist", "Garnish", A)],
    "gin-rickey": [TOP("Soda water"), LW],
    "bees-knees": [("Lemon twist", "Garnish", A)],
    "tom-collins": [TOP("Soda water"), ("Lemon slice", "Garnish", A), CH],
    "southside": [("Mint", "Gently press 6–8 leaves in your glass", B), ("Mint sprig", "Garnish", A)],
    "french-75": [TOP("Prosecco or champagne"), ("Lemon twist", "Garnish", A)],
    "clover-club": [("Raspberries", "Garnish", A)],
    "negroni": [OP],
    "gin-and-tonic": [TOP("Tonic water"), LW],
    "salty-dog": [("Salt", "Rim the glass", B)],
    "whiskey-sour": [("Lemon wedge", "Garnish", A), CH],
    "old-fashioned": [("Bitters", "2 dashes", A), OP],
    "manhattan": [("Bitters", "2 dashes", A), CH],
    "gold-rush": [("Lemon twist", "Garnish", A)],
    "brown-derby": [("Grapefruit twist", "Garnish", A)],
    "boulevardier": [OP],
    "whiskey-smash": [("Mint", "Muddle 6–8 leaves in the glass", B), ("Lemon wedge", "Muddle with the mint", B)],
    "kentucky-mule": [TOP("Ginger beer"), LW],
    "whiskey-ginger": [TOP("Ginger ale"), LW],
    "penicillin": [("Lemon twist", "Garnish", A)],
    "ward-8": [CH],
    "sidecar": [("Sugar", "Rim the glass (optional)", B), ("Orange twist", "Garnish", A)],
    "espresso-martini": [("Coffee beans", "3 on top", A)],
    "white-russian": [], "black-russian": [],
    "mudslide": [("Chocolate syrup", "Drizzle inside the glass (optional)", B)],
    "amaretto-sour": [CH],
    "godfather": [],
    "irish-iced-coffee": [("Whipped cream", "On top (optional)", A)],
    "mimosa": [("Champagne flute", "Use it as your glass, no ice", B), TOP("Prosecco or champagne")],
    "virgin-colada": [("Pineapple wedge", "Garnish", A)],
    "shirley-temple": [GREN, TOP("Ginger ale or lemon-lime soda"), CH],
    "sunrise-cooler": [GREN_SINK, OS],
    "cranberry-fizz": [TOP("Soda water"), LW],
    "tropical-punch": [GREN, OS],
    "nojito": [("Mint", "Muddle 6–8 leaves in the glass", B), TOP("Soda water"), LW],
    "fresh-limeade": [TOP("Cold water or soda water"), LWH],
}

missing = [x["id"] for x in DRINKS if x["id"] not in SERVE or x["id"] not in HAND]
assert not missing, f"by-hand data missing for {missing}"


def hand_for(drink_id: str) -> list[dict]:
    items = ICE[SERVE[drink_id]] + HAND[drink_id]
    # before (while the cup mixes): rims and muddling first, then ice into the glass
    before = sorted((i for i in items if i[2] == B), key=lambda i: 1 if i[0] == "Ice" else 0)
    after = [i for i in items if i[2] == A]
    return [{"item": i, "note": n, "when": w} for i, n, w in before + after]


for _x in DRINKS:
    _x["hand"] = hand_for(_x["id"])
    _x["serve"] = SERVE[_x["id"]]
    _x["extra"] = ""   # superseded by the structured list
