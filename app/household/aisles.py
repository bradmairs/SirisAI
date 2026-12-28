"""Which part of the shop a thing is in, going by its name (NEXT_VERSION). No shop is asked, and nothing leaves this machine.

The last word usually says what a thing is ("chicken stock" is stock, "apple juice" is juice), so the match nearest the end
wins, and the longest one there ("ice cream", "peanut butter"). "Frozen" and "tinned" in front decide it by themselves.
You can put a thing somewhere else by saying so.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from app.household.usuals import key

if TYPE_CHECKING:
    from app.core.siris import SirisAI

OWN_KEY = "shopping:sections"   # {key: section}, as you've said
ELSE = "Everything else"
# In the order they're usually come to, with the cold things last.
SECTIONS: dict[str, str] = {
    "Fruit and veg": """apple, apricot, artichoke, asparagus, avocado, avo, banana, basil, bean sprout, beetroot, berry, blueberry, bok choy, broccoli, broccolini, brussels sprout,
        cabbage, capsicum, carrot, cauliflower, cauli, celery, cherry, chilli, chives, choy sum, coriander, corn cob, courgette, cucumber, dill, eggplant, fennel, fig, fruit, garlic,
        ginger, grapefruit, grape, green bean, herb, kale, kiwi, kiwifruit, kumara, leek, lemon, lettuce, lime, lychee, mandarin, mango, melon, mint, mushroom, nectarine, onion, orange,
        papaya, parsley, parsnip, passionfruit, peach, pear, pineapple, plum, pomegranate, potato, pumpkin, radish, raspberry, rhubarb, rocket, rosemary, salad, salad mix, shallot,
        silverbeet, snow pea, spinach, spring onion, sprout, spud, squash, strawberry, swede, sweet potato, sweetcorn, thyme, tomato, turnip, vegetable, veg, veggie, watermelon, zucchini""",
    "Bakery": """bagel, baguette, bread, bread roll, brioche, bun, burger bun, cake, cinnamon bun, crumpet, croissant, donut, english muffin, flatbread, focaccia, hot cross bun, hot dog bun, loaf, muffin,
        naan, pita, pita bread, raisin toast, roll, sourdough, toast, tortilla, wrap""",
    "Meat and deli": """bacon, beef, chicken, chicken breast, chicken thigh, chop, chorizo, cold meat, cutlet, deli meat, diced beef, duck, fillet, fish, ham, hommus, hummus, kransky, lamb, meat, meatball, mince,
        olive, pastrami, pork, prawn, prosciutto, roast, salami, salmon, sausage, hot dog, frankfurt, saveloy, schnitzel, seafood, snag, steak, tofu, turkey, veal, dip, tzatziki, kebab, rissole, patty, burger patty""",
    "Fridge": """butter, buttermilk, camembert, brie, cheddar, cheese, cottage cheese, cream, cream cheese, custard, dairy, egg, feta, fetta, fresh pasta, haloumi, halloumi, margarine, milk, almond milk, oat milk, soy milk,
        mozzarella, parmesan, puff pastry, ricotta, sour cream, thickened cream, yoghurt, yogurt, yoghurt pouch, kefir, tempeh""",
    "Pantry": """baked bean, baking powder, baking soda, barley, bean, bicarb, bread crumb, breadcrumb, broth, burrito kit, taco kit, taco shell, taco, caster sugar, cereal, chickpea, chutney, cocoa, coconut cream, coconut milk,
        cornflake, cornflour, couscous, cracker, curry paste, curry powder, dressing, flour, gravy, gravox, honey, jam, jelly, anchovy, bay leaf, bay leaves, kidney bean, lentil, macaroni, maple syrup, mayo, mayonnaise, muesli, mustard,
        nut butter, noodle, nutella, oat, oil, olive oil, pasta, pasta sauce, paste, peanut butter, pepper, pesto, pickle, porridge, quinoa, relish, rice, rice cracker, salsa, salt, sauce, seasoning, soup, soy sauce, spaghetti,
        spice, spread, stock, stock cube, sugar, syrup, tomato paste, tomato sauce, tuna, vanilla, vegemite, vinegar, weetbix, weet-bix, yeast, protein powder, sultana, dried fruit, seed, penne, passata, lasagne sheet, paprika, cumin, turmeric, oregano, cinnamon""",
    "Snacks": """almond, biscuit, cookie, cashew, chip, chocolate, chocolate chip, corn chip, dark chocolate, lolly, milk chocolate, muesli bar, nut, peanut, popcorn, pretzel, protein bar, snack, tim tam, walnut, chewing gum, gum, mint lolly""",
    "Drinks": """beer, cider, coffee, coffee bean, coffee pod, coke, coconut water, cordial, cola, drink, energy drink, ginger ale, ginger beer, hot chocolate, iced coffee, iced tea, juice, kombucha, lemonade, mineral water, milo, pepsi, pod, red wine,
        soda, soda water, soft drink, sparkling water, sports drink, tea, tea bag, tonic, tonic water, water, white wine, wine""",
    "Household": """air freshener, al foil, alfoil, aluminium foil, baking paper, battery, bin bag, bin liner, bleach, bulb, candle, cleaner, cling wrap, clingwrap, detergent, dish soap, dishwasher tablet, dishwashing liquid, dishwashing tablet, fabric softener,
        foil, freezer bag, garbage bag, glad wrap, kitchen towel, laundry liquid, laundry powder, light bulb, lightbulb, lunch bag, match, napkin, paper plate, paper towel, rubbish bag, sandwich bag, scourer, serviette, sponge, stain remover, tin foil, toilet cleaner,
        toilet paper, toilet roll, loo paper, loo roll, washing liquid, washing powder, washing up liquid, wd40, ziplock bag, zip lock bag""",
    "Health and beauty": """antacid, band aid, bandaid, bandage, body wash, conditioner, contact lens solution, cotton bud, cotton wool, dental floss, deodorant, face wash, floss, hair gel, hand cream, hand soap, hand wash, ibuprofen, lip balm, makeup, moisturiser, mouthwash, nurofen, pad, panadol,
        paracetamol, plaster, razor, razor blade, sanitiser, shampoo, shaver, shaving cream, shower gel, soap, sunscreen, tampon, tissue, toothbrush, toothpaste, vitamin, berocca, wipe, magnesium, electrolyte""",
    "Baby": "baby food, baby formula, baby wipe, formula, nappy, dummy",
    "Pets": "bird seed, cat food, cat litter, dog biscuit, dog food, dog treat, fish food, kitty litter, litter, pet food, puppy food, kitten food, poo bag",
    "Freezer": """dumpling, fish finger, frozen berry, frozen chip, frozen dinner, frozen fruit, frozen pea, frozen pizza, frozen vegetable, gelato, hash brown, ice, ice block, ice cream, icecream, icy pole, party pie, pea, pie, pizza, sorbet, spring roll, sausage roll, paddle pop""",
}
_WHERE = {tuple(key(w).split()): name for name, ws in SECTIONS.items() for w in ws.split(",") if w.strip()}
_LONGEST = max(map(len, _WHERE))
_FROZEN = re.compile(r"\bfrozen\b", re.I)
_TINNED = re.compile(r"^(?:\d+ (?:x )?)?(?:(?:a |some )?(?:tins?|cans?|jars?|packets?) of |(?:tinned|canned|jarred|dried) )", re.I)
_NAMES = {   # how a section may be called
    "Fruit and veg": r"fruit(?: (?:and|&|n) ve(?:g|ggies|getables?))?|ve(?:g|ggies|getables?)(?: (?:and|&) fruit)?|fresh produce|produce|greengrocer'?s?", "Bakery": r"baker(?:y|'?s)|bread",
    "Meat and deli": r"meat(?: (?:and|&) deli)?|deli(?:catessen)?|butcher'?s?|seafood|fish", "Fridge": r"fridge|refrigerated|dairy|chilled|cold",
    "Pantry": r"pantry|dry goods|tinned|canned|baking", "Snacks": r"snacks?|biscuits?|lolly|lollies|confectionery|chips", "Drinks": r"drinks?|tea and coffee|beverages?|bottle ?shop|bottle-o",
    "Household": r"household|cleaning|laundry", "Health and beauty": r"health(?: (?:and|&) beauty)?|beauty|bathroom|toiletries|chemist|pharmacy", "Baby": r"baby|babies", "Pets": r"pets?|cat|dog",
    "Freezer": r"freezer|frozen(?: food)?", ELSE: r"everything else|other|misc(?:ellaneous)?",
}


def called(said: str) -> str | None:
    """The section `said` names: "the frozen aisle", "dairy"."""
    bare = re.sub(r"^(?:the|my) | (?:sections?|aisles?|department|bit|part|counter|cabinet|things|stuff|food)$", "", said.strip().lower())
    return next((name for name, shape in _NAMES.items() if re.fullmatch(shape, bare)), None)


def section(name: str, own: dict[str, str] | None = None) -> str:
    bare = key(name)
    if own and bare in own:
        return own[bare]
    if _FROZEN.search(name):
        return "Freezer"
    ws = bare.split()
    for end in range(len(ws), 0, -1):
        for n in range(min(_LONGEST, end), 0, -1):
            if found := _WHERE.get(tuple(ws[end - n:end])):
                return "Pantry" if found in ("Fruit and veg", "Meat and deli") and _TINNED.match(name) else found
    return ELSE


def own(siris: "SirisAI") -> dict[str, str]:
    return dict(siris.state.get(OWN_KEY) or {})


def put(siris: "SirisAI", name: str, where: str) -> dict[str, str]:
    """You've said where it is."""
    found = called(where) or next((s for s in (*SECTIONS, ELSE) if s.lower() == where.strip().lower()), None)
    if found is None:
        raise ValueError(f"The sections are {', '.join(SECTIONS)}.")
    bare = key(name)
    if not bare:
        raise ValueError("Say what it is.")
    kept = own(siris)
    kept.pop(bare, None)
    siris.state.set(OWN_KEY, dict([*kept.items(), (bare, found)][-300:]))
    return {"item": name, "section": found}


def sort(names: list[str], mine: dict[str, str] | None = None) -> list[tuple[str, list[str]]]:
    """In the order they're come to, and as they were listed within each."""
    rows: dict[str, list[str]] = {}
    for n in names:
        rows.setdefault(section(n, mine), []).append(n)
    return [(s, rows[s]) for s in (*SECTIONS, ELSE) if s in rows]


__all__ = ["ELSE", "SECTIONS", "called", "own", "put", "section", "sort"]
