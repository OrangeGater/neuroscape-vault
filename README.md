# Neuroscape Vault

A Collectr-style collection tracker for the Neuroscape TCG (Genesis Unlimited, foils, alt arts, promos, tokens and sealed product). Styled in RAM Channel's colors.

- **Portfolio**: total value, value-over-time chart, cost basis, gain/loss, set completion.
- **Card database**: every card with art, search, filters, and links to RAM Channel and Elderwood listings.
- **Collection / Wishlist**: quantity, condition, price paid, your own value, notes.
- **Price sources**: the stores to scan are listed in `data/sources.json`. Edit them with **Edit price sources** at the bottom-left of the site (the round button above the tab bar on phones): turn stores on or off, reorder them (the top store is the main price), or add any Shopify store by pasting its Neuroscape page link. Saving needs a fine-grained GitHub token with *Contents: Read and write* on this repo (kept only in your browser), or use the panel's *Edit on GitHub instead* button. Saving the list starts a scan right away.
- **Prices**: every night at 11:00 PM US Central the *Update prices* GitHub Action scans both stores and updates `data/prices.json` when a price changed. It which reads each store's public Shopify product feed. Prices come from the top store that's on (Elderwood by default). When it's sold out of a card, the next store down is used (RAM Channel by default). Items the top store doesn't sell have no price, except **promos**: their estimated price is the median of every store's current price and the eBay prices listed in `data/promo-estimates.json` (edit that file to add more price points). Per-card price history is kept in `data/price-history.json`.

**Accounts**: press **Sign in** (top right) to sign in with Google or email and password. Your collection, wishlist and portfolio history then sync across every device you sign in on; changes made on two devices are merged card by card (the most recent change to each card wins). Sign-in uses Firebase (`cloud.js`, settings in `firebase-config.js`). Firestore security rules, so each account can only read and write its own data:

```
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    match /users/{uid} {
      allow read, write: if request.auth != null && request.auth.uid == uid;
    }
  }
}
```

Your collection is also always saved in your browser (localStorage). Use **Export backup** in the sidebar to keep a copy or move it to another device, and **Import** to load it.

## Files

| Path | What it is |
| --- | --- |
| `index.html` | The whole app (no build step) |
| `catalog.json` | Card list, one record per line, built from the stores' product sitemaps |
| `img/` | 300px WebP card thumbnails |
| `data/` | Prices written by the Action |
| `scripts/update_prices.py` | Price fetcher (Python standard library only) |

Run the price update by hand from the repo's **Actions** tab → *Update prices* → **Run workflow** (or the sidebar's **Scan now** link).

**To stop the nightly scan:** Actions tab → *Update prices* → **⋯** → **Disable workflow** (Enable workflow turns it back on).

Card images and names belong to Neuroscape, LLC. Prices and listings come from RAM Channel and Elderwood Strategy & Collectible Card Games.
