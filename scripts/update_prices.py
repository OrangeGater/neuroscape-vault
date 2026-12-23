"""Fetch Neuroscape single prices from RAM Channel and Elderwood (Shopify stores).

Writes data/prices.json and appends to data/price-history.json.
Runs daily from .github/workflows/update-prices.yml. Standard library only.
If a store refuses (HTTP 429 etc.), that store's previous prices are kept.
"""
import json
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
UA = "NeuroscapeVault/1.0 (personal collection tracker; one run per day; github.com)"

STORES = {
    "ram": {"base": "https://www.ramchannel.com", "collections": ["neuroscape-singles", "neuroscape"]},
    "elder": {"base": "https://elderwoodscc.com", "collections": ["neuroscape"]},
}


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


META = ROOT / "data" / "store-meta.json"
store_meta = {}


def fetch_store(base, collections, key=None):
    """Return {handle: (lowest_price, available)} for every product in the collections."""
    out = {}
    meta = store_meta.setdefault(key, {}) if key else {}
    for col in collections:
        page = 1
        while True:
            data = get_json(f"{base}/collections/{col}/products.json?limit=250&page={page}")
            products = data.get("products", [])
            for p in products:
                variants = p.get("variants") or []
                prices = [float(v["price"]) for v in variants if v.get("price") not in (None, "")]
                if not prices:
                    continue
                avail_prices = [float(v["price"]) for v in variants if v.get("available") and v.get("price")]
                low = min(avail_prices) if avail_prices else min(prices)
                # per-printing prices: RAM Channel sells foils as a variant of the same product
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
                out[p["handle"]] = by_print or {"std": (round(low, 2), bool(avail_prices))}
                tags = p.get("tags") or []
                if isinstance(tags, str):
                    tags = [t.strip() for t in tags.split(",") if t.strip()]
                meta[p["handle"]] = {
                    "type": p.get("product_type") or "",
                    "tags": tags,
                    "options": [o.get("name") for o in (p.get("options") or [])],
                    "variants": [v.get("title") for v in variants][:6],
                }
            print(f"  {col} page {page}: {len(products)} products", flush=True)
            if len(products) < 250:
                break
            page += 1
            time.sleep(3)
        time.sleep(3)
    return out


def pick(handles, listing, kind="std"):
    """Lowest available price across a card's listings, else lowest listed price.
    kind: 'std' for regular printings, 'foil' to read only the Foil variant of RAM Channel products."""
    found = []
    for h in handles:
        prints = listing.get(h)
        if not prints:
            continue
        if kind in prints:
            found.append(prints[kind])
        elif kind == "std" and len(prints) == 1:
            found.append(next(iter(prints.values())))
    if not found:
        return None, None
    avail = [p for p, a in found if a]
    if avail:
        return min(avail), True
    return min(p for p, _ in found), False


def market_price(rec):
    """Elderwood first; if Elderwood is sold out or doesn't list it, RAM Channel.
    Same rule as priceInfo() in index.html."""
    def ok(v):
        return isinstance(v, (int, float)) and v > 0
    if ok(rec.get("elder")) and rec.get("elderAvail") is not False:
        return rec["elder"]
    if ok(rec.get("ram")) and rec.get("ramAvail") is not False:
        return rec["ram"]
    if ok(rec.get("elder")):
        return rec["elder"]
    if ok(rec.get("ram")):
        return rec["ram"]
    return None


def main():
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    old = json.loads(PRICES.read_text(encoding="utf-8")) if PRICES.exists() else {"cards": {}}
    old_cards = old.get("cards", {})

    listings, ok = {}, {}
    for key, cfg in STORES.items():
        print(f"Fetching {key} ({cfg['base']})", flush=True)
        try:
            listings[key] = fetch_store(cfg["base"], cfg["collections"], key)
            ok[key] = True
            print(f"  {len(listings[key])} priced listings", flush=True)
        except Exception as e:  # keep the previous prices for this store
            print(f"  FAILED: {e}", flush=True)
            listings[key], ok[key] = {}, False

    if not any(ok.values()):
        print("No store could be reached; leaving prices unchanged.")
        return 0

    by_id = {c["id"]: c for c in catalog}
    cards = {}
    for c in catalog:
        prev = old_cards.get(c["id"], {})
        rec = {}
        for key, field in (("ram", "ram"), ("elder", "elder")):
            handles, kind = c.get(field) or [], "std"
            if key == "ram" and c.get("variant") == "foil":
                # RAM Channel lists the foil as a variant on the regular card's product
                base = by_id.get(c["id"][:-1], {})
                handles, kind = base.get("ram") or [], "foil"
            if ok[key]:
                price, avail = pick(handles, listings[key], kind)
            else:
                price, avail = prev.get(key), prev.get(key + "Avail")
            if price is not None:
                rec[key] = price
                rec[key + "Avail"] = avail
        if rec:
            cards[c["id"]] = rec

    now = datetime.now(timezone.utc)
    PRICES.parent.mkdir(parents=True, exist_ok=True)
    PRICES.write_text(json.dumps({
        "updated": now.isoformat(timespec="seconds"),
        "sources": {k: ("ok" if v else "unreachable") for k, v in ok.items()},
        "cards": cards,
    }, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")

    history = json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else {}
    day = now.date().isoformat()
    for cid, rec in cards.items():
        price = market_price(rec)
        if price is None:
            continue
        pts = [p for p in history.get(cid, []) if p[0] != day]
        pts.append([day, price])
        history[cid] = pts[-365:]
    HISTORY.write_text(json.dumps(history, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")

    if all(ok.values()):
        META.write_text(json.dumps(store_meta, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")

    print(f"Wrote prices for {len(cards)} of {len(catalog)} catalog items.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
