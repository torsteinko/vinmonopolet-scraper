#!/usr/bin/env python3
"""Hent alle varer i én kategori som er på lager i en Vinmonopolet-butikk.

Bruker nettstedets eget JSON-API (samme filter som søkesiden):
  https://www.vinmonopolet.no/search?q=:relevance:availableInStores:<id>:mainCategory:<kategori>

Eksempler:
  python3 api_scraper.py                                  # interaktiv butikk- og kategorivalg
  python3 api_scraper.py --store Surnadal --category rødvin
  python3 api_scraper.py --store 312 --category hvitvin
  python3 api_scraper.py --list-stores

Skriver to CSV-filer per kjøring:
  vinmonopolet_<butikk>_<kategori>.csv            (name, price – samme format som scraper.py)
  vinmonopolet_<butikk>_<kategori>_detaljert.csv  (flere felter)
"""
import argparse
import csv
import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

SEARCH_API = "https://www.vinmonopolet.no/vmpws/v2/vmp/products/search"
STORES_API = "https://www.vinmonopolet.no/vmpws/v2/vmp/stores"
HEADERS = {"User-Agent": "Mozilla/5.0"}
PAGE_SIZE = 24  # API-et bruker 24 per side uansett hva man ber om

# kategori-kode -> (visningsnavn, filnavn-del)
CATEGORIES = {
    "rødvin": ("Rødvin", "red_wines"),
    "hvitvin": ("Hvitvin", "white_wines"),
    "rosévin": ("Rosévin", "rose_wines"),
    "musserende_vin": ("Musserende vin", "sparkling_wines"),
    "perlende_vin": ("Perlende vin", "perlende_vin"),
    "sterkvin": ("Sterkvin", "sterkvin"),
    "øl": ("Øl", "ol"),
    "sider": ("Sider", "sider"),
    "mjød": ("Mjød", "mjod"),
    "sake": ("Sake", "sake"),
    "fruktvin": ("Fruktvin", "fruktvin"),
    "aromatisert_vin": ("Aromatisert vin", "aromatisert_vin"),
    "brennevin": ("Brennevin", "brennevin"),
    "alkoholfritt": ("Alkoholfritt", "alkoholfritt"),
}


def get_json(url, attempts=3):
    """GET JSON med enkel retry."""
    last_err = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:  # nettverksfeil / midlertidig 5xx
            last_err = e
            time.sleep(1 + i)
    raise RuntimeError(f"Fikk ikke hentet {url}: {last_err}")


def fetch_stores():
    """Alle butikker fra API-et: liste av dicts med id og displayName."""
    stores, page, pages = [], 0, None
    while True:
        url = STORES_API + "?" + urllib.parse.urlencode({"pageSize": 100, "currentPage": page})
        data = get_json(url)
        if pages is None:
            pages = data["pagination"]["totalPages"]
        stores.extend(data.get("stores", []))
        page += 1
        if page >= pages:
            break
        time.sleep(0.2)
    return [{"id": str(s["id"]), "name": s.get("displayName") or str(s["id"])} for s in stores]


def resolve_store(stores, query):
    """Finn butikk(er) ut fra id eller (del av) navn."""
    query = str(query).strip()
    by_id = [s for s in stores if s["id"] == query]
    if by_id:
        return by_id
    q = query.lower()
    return [s for s in stores if q in s["name"].lower()]


def normalize_category(value):
    """Godta både kode ('rødvin') og visningsnavn, returner kode."""
    v = value.strip().lower().replace(" ", "_")
    if v in CATEGORIES:
        return v
    for code, (label, _) in CATEGORIES.items():
        if v in (code.lower(), label.lower().replace(" ", "_")):
            return code
    raise SystemExit(f"Ukjent kategori: {value!r}. Gyldige: {', '.join(CATEGORIES)}")


def slugify(text):
    """Filnavn-vennlig versjon av butikknavn (ø->o, å->a, æ->ae ...)."""
    text = text.replace("ø", "o").replace("Ø", "O").replace("å", "a").replace("Å", "A")
    text = text.replace("æ", "ae").replace("Æ", "Ae")
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return text or "butikk"


def val(d, *keys, default=""):
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur or cur[k] is None:
            return default
        cur = cur[k]
    return cur


def fetch_products(store_id, category):
    """Alle produkter for butikk+kategori, paginert med currentPage."""
    query = f":relevance:availableInStores:{store_id}:mainCategory:{category}"
    products, seen, page, pages, total = [], set(), 0, None, None
    while True:
        url = SEARCH_API + "?" + urllib.parse.urlencode(
            {"q": query, "pageSize": PAGE_SIZE, "currentPage": page}
        )
        data = get_json(url)
        if pages is None:
            pages = data["pagination"]["totalPages"]
            total = data["pagination"]["totalResults"]
            print(f"Butikk {store_id}: {total} treff, {pages} sider")
        batch = data.get("products", [])
        for p in batch:
            if p["code"] not in seen:
                seen.add(p["code"])
                products.append(p)
        page += 1
        if page >= pages or not batch:
            break
        time.sleep(0.35)
    return products


def stock_in_store(product, store_name):
    infos = val(product, "productAvailability", "storesAvailability", "infos", default=[]) or []
    info = next((i for i in infos if i.get("location") == store_name), None)
    if info is None:
        info = infos[0] if infos else {}
    return str(info.get("availability", ""))


def scrape(store, category):
    code = category
    label, file_part = CATEGORIES[code]
    store_slug = slugify(store["name"])
    print(f"Henter {label.lower()} i {store['name']} (butikk {store['id']}) ...")
    products = fetch_products(store["id"], code)

    rows = []
    for p in products:
        avail = stock_in_store(p, store["name"])
        m = re.search(r"\d+", avail)
        rows.append({
            "kode": p["code"],
            "navn": p["name"],
            "pris": float(val(p, "price", "value") or 0),
            "volum_cl": val(p, "volume", "value"),
            "alkohol_pct": val(p, "alcohol", "value"),
            "land": val(p, "main_country", "name"),
            "distrikt": val(p, "district", "name"),
            "utvalg": p.get("product_selection", ""),
            "lager": int(m.group(0)) if m else "",
            "lenke": "https://www.vinmonopolet.no" + p.get("url", ""),
        })
    rows.sort(key=lambda r: (-float(r["pris"]), r["navn"]))

    simple_name = f"vinmonopolet_{store_slug}_{file_part}.csv"
    detail_name = f"vinmonopolet_{store_slug}_{file_part}_detaljert.csv"

    with open(simple_name, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["name", "price"])
        for r in rows:
            w.writerow([r["navn"], f"{r['pris']:.2f}".replace(".", ",")])

    cols = ["kode", "navn", "pris", "volum_cl", "alkohol_pct", "land",
            "distrikt", "utvalg", "lager", "lenke"]
    with open(detail_name, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)

    print(f"Skrev {len(rows)} varer -> {simple_name} og {detail_name}")


def pick(items, prompt):
    """Nummerert valg fra liste. Returnerer 0-basert indeks, eller None for nytt søk."""
    for i, it in enumerate(items, 1):
        print(f"{i}. {it}")
    while True:
        raw = input(prompt).strip()
        if raw in ("", "0"):
            return None
        if raw.isdigit() and 1 <= int(raw) <= len(items):
            return int(raw) - 1
        print("Ugyldig valg.")


def interactive_store(stores):
    while True:
        q = input("Søk etter butikk (eller trykk Enter for alle): ").strip().lower()
        matches = [s for s in stores if q in s["name"].lower()] if q else stores
        if not matches:
            print("Ingen treff, prøv igjen.")
            continue
        print(f"\n--- Butikker ({len(matches)}) ---")
        chosen = pick(matches, "\nVelg nummer (0 for nytt søk): ")
        if chosen is None:
            continue
        return matches[chosen]


def interactive_category():
    while True:
        items = [f"{label} ({code})" for code, (label, _) in CATEGORIES.items()]
        idx = pick(items, "\nVelg kategori (nummer): ")
        if idx is not None:
            return list(CATEGORIES)[idx]


def main():
    ap = argparse.ArgumentParser(description="Vinmonopolet-skraper via JSON-API (alle butikker og kategorier).")
    ap.add_argument("--store", help="Butikk-ID eller (del av) butikknavn, f.eks. 312 eller Surnadal")
    ap.add_argument("--category", help="Kategori, f.eks. rødvin, hvitvin, øl (standard: rødvin)")
    ap.add_argument("--list-stores", action="store_true", help="List alle butikker og avslutt")
    args = ap.parse_args()

    stores = fetch_stores()

    if args.list_stores:
        for s in sorted(stores, key=lambda x: x["name"]):
            print(f"{s['id']:>5}  {s['name']}")
        return

    if args.store:
        matches = resolve_store(stores, args.store)
        if not matches:
            raise SystemExit(f"Fant ingen butikk for {args.store!r}. Bruk --list-stores.")
        if len(matches) > 1:
            names = ", ".join(f"{s['name']} ({s['id']})" for s in matches[:10])
            raise SystemExit(f"Flere butikker matcher {args.store!r}: {names}. Presiser med ID.")
        store = matches[0]
    else:
        store = interactive_store(stores)

    if args.category:
        category = normalize_category(args.category)
    else:
        category = interactive_category() if args.store is None else "rødvin"

    scrape(store, category)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
