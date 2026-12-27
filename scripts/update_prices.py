"""Scan Neuroscape single prices from the stores listed in data/sources.json (Shopify stores).

Writes data/prices.json and appends to data/price-history.json.
Runs nightly at 11 PM US Central from .github/workflows/update-prices.yml, and whenever
data/sources.json changes. Standard library only.

Price rule (same as priceInfo() in index.html):
  - The first store in sources.json that is turned on is the main store; its price is used.
  - When the main store is sold out, the next store down that has the card in stock is used
    (or, if none has it in stock, the next store down that lists it).
  - Cards the main store doesn't list get no price, except promos: they get an estimate,
    the median of every store's price plus the eBay prices in data/promo-estimates.json.

Elderwood ("elder") and RAM Channel ("ram") are matched through the product handles in
catalog.json. Any other store is matched by product title (card name plus foil / alt art words).
If a store can't be reached (HTTP 429 etc.), its previous prices are kept.
prices.json "updated" changes only when a price changed.
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "catalog.json"
PRICES = ROOT / "data" / "prices.json"
HISTORY = ROOT / "data" / "price-history.json"
META = ROOT / "data" / "store-meta.json"
PROMO_EST = ROOT / "data" / "promo-estimates.json"
SOURCES = ROOT / "data" / "sources.json"
UA = "NeuroscapeVault/1.0 (personal collection tracker; one run per day; github.com)"
BUILT_IN = ("elder", "ram")  # matched by catalog handles
MAX_PAGES = 40

DEFAULT_STORES = [
    {"key": "elder", "name": "Elderwood", "url": "https://elderwoodscc.com", "collection": "neuroscape", "on": True},
    {"key": "ram", "name": "RAM Channel", "url": "https://www.ramchannel.com", "collection": "neuroscape-singles", "on": True},
]


def load_stores():
    """Turned-on stores from sources.json, in order, with bad entries skipped."""
    raw = None
    try:
        raw = json.loads(SOURCES.read_text(encoding="utf-8")).get("stores")
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"sources.json can't be read ({e}); using the default stores", flush=True)
    if not isinstance(raw, list) or not raw:
        raw = DEFAULT_STORES
    out, seen = [], set()
    for s in raw[:12]:
        if not isinstance(s, dict) or s.get("on") is False:
            continue
        key = str(s.get("key") or "").lower()
        m = re.match(r"^https?://([a-z0-9-]+(\.[a-z0-9-]+)+)(/|$)", str(s.get("url") or "").strip().lower())
        col = str(s.get("collection") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9]{1,20}", key) or key in seen or not m or not re.fullmatch(r"[a-z0-9-]{0,120}", col):
            print(f"Skipping a store entry that isn't valid: {s!r}", flush=True)
            continue
        seen.add(key)
        out.append({"key": key, "name": str(s.get("name") or key)[:40], "base": "https://" + m.group(1), "collection": col})
    return out


def get_json(url, tries=4):
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < tries - 1:
                wait = int(e.headers.get("Retry-After") or 60)
                print(f"  429 on {url}, waiting {wait}s", flush=True)
                time.sleep(min(wait, 120) + 2)
                continue
            raise
    raise RuntimeError("unreachable")


store_meta = {}


def fetch_store(base, collection, key):
    """Return ({handle: {print_kind: (price, available)}}, [(handle, title, extra_text)])."""
    listing, products_out = {}, []
    meta = store_meta.setdefault(key, {})
    path = f"/collections/{collection}/products.json" if collection else "/products.json"
    page = 1
    while page <= MAX_PAGES:
        data = get_json(f"{base}{path}?limit=250&page={page}")
        if not isinstance(data, dict) or "products" not in data:
            raise RuntimeError("not a Shopify product feed")
        products = data.get("products") or []
        for p in products:
            variants = p.get("variants") or []
            by_print = {}
            for v in variants:
                if v.get("price") in (None, ""):
                    continue
                title = (v.get("title") or "").lower()
                kind = "surge" if "surge" in title else "foil" if "foil" in title else "std"
                pr, av = float(v["price"]), bool(v.get("available"))
                cur = by_print.get(kind)
                if cur is None or (av and not cur[1]) or (av == cur[1] and pr < cur[0]):
                    by_print[kind] = (round(pr, 2), av)
            if not by_print:
                continue
            listing[p["handle"]] = by_print
            tags = p.get("tags") or []
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            products_out.append((p["handle"], p.get("title") or "", " ".join([p.get("product_type") or "", p.get("vendor") or "", *tags])))
            if key in BUILT_IN:
                meta[p["handle"]] = {
                    "type": p.get("product_type") or "",
                    "tags": tags,
                    "options": [o.get("name") for o in (p.get("options") or [])],
                    "variants": [v.get("title") for v in variants][:6],
                }
        print(f"  page {page}: {len(products)} products", flush=True)
        if len(products) < 250:
            break
        page += 1
        time.sleep(3)
    return listing, products_out


def norm(s):
    s = s.lower().replace("&", " and ").replace("'", "").replace("\u2019", "")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def match_by_title(catalog, products, need_neuroscape):
    """Match another store's products to catalog cards by title. Returns {card_id: [(handle, kind)]}."""
    names = {}
    for c in catalog:
        if c.get("set") == "PRM":  # promo names repeat base-card names; not matched by title
            continue
        n = norm(c["name"])
        if n:
            names.setdefault(n, []).append(c)
    found = {}
    for handle, title, extra in products:
        t = norm(title)
        if need_neuroscape and "neuroscape" not in norm(title + " " + extra):
            continue
        if re.search(r"\b(kickstarter|promo|proxy)\b", t):
            continue
        # multi-card listings (playsets, lots) would look like one expensive card
        if re.search(r"\b(playset|playsets|lot|lots|bundle|\d+ ?x|x ?\d+|set of \d+)\b", t):
            continue
        padded = f" {t} "
        hits = [n for n in names if f" {n} " in padded]
        if not hits:
            continue
        best = max(len(n) for n in hits)
        hits = [n for n in hits if len(n) == best]
        if len(hits) != 1:
            continue
        cards = names[hits[0]]
        flag = ("alt" if re.search(r"\balt(ernate)? art\b", t) else
                "serialized" if "serial" in t else
                "foil" if re.search(r"\b(foil|holo|surge|chroma)\b", t) else "normal")
        nums = {int(x) for x in re.findall(r"\b(\d{1,3})\b", t)}

        def choose(variants):
            cs = [c for c in cards if c.get("variant") in variants]
            if nums:  # a card number in the title must be this card's number (e.g. Art Rare #257 isn't #013)
                cs = [c for c in cs if not c.get("num") or c.get("num") in nums]
            return cs[0]["id"] if len(cs) == 1 else None

        if flag == "normal":
            cid = choose(("normal", "sealed", "token"))
            if cid:
                found.setdefault(cid, []).append((handle, "std"))
            fid = choose(("foil",))  # used only if this product has a Foil variant
            if fid:
                found.setdefault(fid, []).append((handle, "foil"))
        else:
            cid = choose((flag,))
            if cid:
                found.setdefault(cid, []).append((handle, "any"))
    return found


def pick(entries, listing):
    """Lowest in-stock price across a card's listings, else lowest listed price.
    entries: [(handle, kind)]; kind 'std', 'foil' (Foil variant only) or 'any'."""
    found = []
    for h, kind in entries:
        prints = listing.get(h)
        if not prints:
            continue
        if kind == "any":
            found += [(p, a, h) for p, a in prints.values()]
        elif kind in prints:
            found.append((*prints[kind], h))
        elif kind == "std" and len(prints) == 1:
            found.append((*next(iter(prints.values())), h))
    if not found:
        return None, None, None
    avail = [f for f in found if f[1]]
    best = min(avail or found, key=lambda f: f[0])
    return best[0], bool(avail), best[2]


def median(vals):
    vals = sorted(vals)
    n = len(vals)
    if not n:
        return None
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2


def ok_price(v):
    return isinstance(v, (int, float)) and v > 0


def choose_price(rec, order, is_promo, promo_points):
    """Set rec['p'] (price used on the site), rec['src'] (store key) and rec['mode']."""
    if is_promo:
        points = [p for p in promo_points if ok_price(p)] + [rec[k] for k in order if ok_price(rec.get(k))]
        if points:
            rec["est"] = rec["p"] = round(median(points), 2)
            rec["estN"] = len(points)
            rec["mode"] = "est"
        return
    main = order[0]
    if not ok_price(rec.get(main)):
        return
    if rec.get(main + "Avail") is not False:
        rec.update(p=rec[main], src=main, mode="main")
        return
    others = [k for k in order[1:] if ok_price(rec.get(k))]
    in_stock = [k for k in others if rec.get(k + "Avail")]
    k = (in_stock or others or [None])[0]
    if k:
        rec.update(p=rec[k], src=k, mode="fallback")
    else:
        rec.update(p=rec[main], src=main, mode="soldout")


def main():
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    old = json.loads(PRICES.read_text(encoding="utf-8")) if PRICES.exists() else {}
    old_cards = old.get("cards", {})
    stores = load_stores()
    if not stores:
        print("No stores are turned on in data/sources.json; leaving prices unchanged.")
        return 0
    order = [s["key"] for s in stores]
    print("Stores, in order: " + ", ".join(f"{s['name']} ({s['base']}/{s['collection'] or ''})" for s in stores), flush=True)

    listings, ok, matched = {}, {}, {}
    for s in stores:
        key = s["key"]
        print(f"Scanning {s['name']}", flush=True)
        try:
            listings[key], products = fetch_store(s["base"], s["collection"], key)
            ok[key] = True
            if key not in BUILT_IN:
                matched[key] = match_by_title(catalog, products, need_neuroscape=not s["collection"])
            print(f"  {len(listings[key])} priced listings", flush=True)
        except Exception as e:  # keep this store's previous prices
            print(f"  FAILED: {e}", flush=True)
            listings[key], ok[key] = {}, False
        time.sleep(3)

    if not any(ok.values()):
        print("No store could be reached; leaving prices unchanged.")
        return 0

    by_id = {c["id"]: c for c in catalog}
    promo_file = json.loads(PROMO_EST.read_text(encoding="utf-8")).get("cards", {}) if PROMO_EST.exists() else {}
    cards, counts = {}, {k: 0 for k in order}
    for c in catalog:
        prev = old_cards.get(c["id"], {})
        rec = {}
        for key in order:
            if key in BUILT_IN:
                handles, kind = c.get(key) or [], "std"
                if key == "ram" and c.get("variant") == "foil":
                    # RAM Channel lists the foil as a variant on the regular card's product
                    handles, kind = by_id.get(c["id"][:-1], {}).get("ram") or [], "foil"
                entries = [(h, kind) for h in handles]
            else:
                entries = matched.get(key, {}).get(c["id"], [])
            if ok[key]:
                price, avail, handle = pick(entries, listings[key])
            else:
                price, avail, handle = prev.get(key), prev.get(key + "Avail"), prev.get(key + "H")
            if price is not None:
                rec[key] = price
                rec[key + "Avail"] = avail
                if handle and key not in BUILT_IN:
                    rec[key + "H"] = handle
                counts[key] += 1
        points = [p.get("price") for p in promo_file.get(c["id"], [])]
        choose_price(rec, order, c.get("set") == "PRM", points)
        if rec:
            cards[c["id"]] = rec

    now = datetime.now(timezone.utc)
    stats = {s["key"]: {"name": s["name"], "ok": ok[s["key"]], "cards": counts[s["key"]]} for s in stores}
    changed = sorted(k for k in set(cards) | set(old_cards) if cards.get(k) != old_cards.get(k))
    if changed:
        print(f"{len(changed)} items changed: {', '.join(changed[:40])}{' ...' if len(changed) > 40 else ''}")
    else:
        print("No prices changed since the last scan.")
    for s in stores:
        print(f"  {s['name']}: {counts[s['key']]} catalog items priced{'' if ok[s['key']] else ' (unreachable; previous prices kept)'}")
    out = {
        "updated": now.isoformat(timespec="seconds") if changed or not old.get("updated") else old["updated"],
        "main": order[0],
        "stores": stats,
        "cards": cards,
    }
    PRICES.parent.mkdir(parents=True, exist_ok=True)
    if out != old:
        PRICES.write_text(json.dumps(out, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")

    history = json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else {}
    day = now.date().isoformat()
    for cid in [c["id"] for c in catalog]:
        price = cards.get(cid, {}).get("p")
        pts = [p for p in history.get(cid, []) if p[0] != day]
        if not ok_price(price):  # no price today: drop any point already written for today
            if pts:
                history[cid] = pts
            else:
                history.pop(cid, None)
            continue
        pts.append([day, price])
        history[cid] = pts[-365:]
    HISTORY.write_text(json.dumps(history, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")

    if all(ok.values()) and {"elder", "ram"} <= set(order):
        META.write_text(json.dumps({k: v for k, v in store_meta.items() if k in BUILT_IN}, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")

    print(f"Wrote prices for {len(cards)} of {len(catalog)} catalog items.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
