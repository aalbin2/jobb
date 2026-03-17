#!/usr/bin/env python3
"""
Jobbannons-skrapare (utan AI / utan API-kostnad)

Metod 1 – JSON-LD (schema.org JobPosting):
  Många jobbsidor bäddar in strukturerad data i HTML för SEO.
  Fungerar med t.ex. Lever, Greenhouse, Workable, Teamtailor m.fl.

Metod 2 – Heuristisk BeautifulSoup:
  Letar efter vanliga HTML-mönster för jobbannonser som reserv.

Användning:
  python job_scraper_free.py https://jobs.lever.co/spotify
  python job_scraper_free.py --file urls.txt --output jobs.json --csv jobs.csv
"""

import json
import csv
import time
import argparse
import sys
import re
from datetime import datetime
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# ─── HTTP ─────────────────────────────────────────────────────────────────────

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "sv-SE,sv;q=0.9,en-US;q=0.8,en;q=0.7",
}


def fetch_page(url: str, timeout: int = 30) -> Optional[tuple[str, str]]:
    """Hämtar HTML och returnerar (html, slutlig_url) eller None."""
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        r.encoding = r.apparent_encoding or "utf-8"
        return r.text, r.url
    except requests.RequestException as e:
        print(f"  [FEL] Kunde inte hämta {url}: {e}", file=sys.stderr)
        return None


# ─── Metod 1: JSON-LD (schema.org/JobPosting) ─────────────────────────────────

def extract_jsonld_jobs(html: str, page_url: str) -> list[dict]:
    """
    Extraherar jobbannonser från JSON-LD-block med @type JobPosting.
    Fungerar på Lever, Greenhouse, Workable, Teamtailor, m.fl.
    """
    soup = BeautifulSoup(html, "lxml")
    jobs = []

    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue

        # Kan vara ett enskilt objekt eller en lista
        items = data if isinstance(data, list) else [data]

        for item in items:
            # Hantera @graph-wrapper
            if item.get("@type") == "Graph" or "@graph" in item:
                items = item.get("@graph", [])
                continue

            type_val = item.get("@type", "")
            types = type_val if isinstance(type_val, list) else [type_val]

            if "JobPosting" not in types:
                continue

            # Plats
            location = None
            loc = item.get("jobLocation") or item.get("applicantLocationRequirements")
            if isinstance(loc, list):
                loc = loc[0]
            if isinstance(loc, dict):
                addr = loc.get("address", {})
                if isinstance(addr, dict):
                    parts = [
                        addr.get("addressLocality"),
                        addr.get("addressRegion"),
                        addr.get("addressCountry"),
                    ]
                    location = ", ".join(p for p in parts if p)
                elif isinstance(addr, str):
                    location = addr
            if not location and item.get("workLocation"):
                location = str(item["workLocation"])

            # Beskrivning – rensa HTML-taggar
            raw_desc = item.get("description", "")
            if raw_desc:
                desc_soup = BeautifulSoup(raw_desc, "lxml")
                description = desc_soup.get_text(" ", strip=True)[:500]
            else:
                description = None

            # Datum
            date = (
                item.get("datePosted")
                or item.get("validThrough")
            )

            # URL
            job_url = item.get("url") or item.get("@id")
            if job_url and not job_url.startswith("http"):
                job_url = urljoin(page_url, job_url)

            jobs.append({
                "title": item.get("title") or item.get("name"),
                "company": _get_company(item, page_url),
                "location": location or item.get("jobLocationType"),
                "date": date,
                "description": description,
                "url": job_url,
            })

    return jobs


def _get_company(item: dict, page_url: str) -> Optional[str]:
    hiring = item.get("hiringOrganization")
    if isinstance(hiring, dict):
        return hiring.get("name")
    if isinstance(hiring, str):
        return hiring
    # Fallback: domännamn
    return urlparse(page_url).hostname


# ─── Metod 2: Heuristisk BeautifulSoup ────────────────────────────────────────

# Vanliga CSS-klasser och attribut på jobbsidor
JOB_SELECTORS = [
    "[data-qa='job-item']",
    "[class*='job-card']",
    "[class*='job_card']",
    "[class*='jobCard']",
    "[class*='posting']",
    "[class*='position-item']",
    "[class*='career-item']",
    "li[class*='job']",
    "article[class*='job']",
    ".opportunity",
    "[class*='vacancy']",
]

TITLE_SELECTORS = [
    "h1", "h2", "h3", "h4",
    "[class*='title']",
    "[class*='position']",
    "[class*='role']",
    "a",
]

LOCATION_SELECTORS = [
    "[class*='location']",
    "[class*='place']",
    "[class*='city']",
    "[data-qa*='location']",
    "[class*='geo']",
]

DATE_SELECTORS = [
    "time",
    "[class*='date']",
    "[class*='posted']",
    "[datetime]",
]


def extract_heuristic_jobs(html: str, page_url: str) -> list[dict]:
    """Heuristisk extraktion med BeautifulSoup som reservmetod."""
    soup = BeautifulSoup(html, "lxml")
    jobs = []
    company = urlparse(page_url).hostname

    # Hitta jobbkort via selektorer
    containers = []
    for sel in JOB_SELECTORS:
        found = soup.select(sel)
        if len(found) >= 2:  # Minst 2 träffar = troligen en lista
            containers = found
            break

    if not containers:
        return []

    for container in containers[:50]:  # Max 50 annonser
        # Titel
        title = None
        for sel in TITLE_SELECTORS:
            el = container.select_one(sel)
            if el and el.get_text(strip=True):
                title = el.get_text(strip=True)
                break
        if not title:
            continue

        # Plats
        location = None
        for sel in LOCATION_SELECTORS:
            el = container.select_one(sel)
            if el:
                location = el.get_text(strip=True)
                break

        # Datum
        date = None
        for sel in DATE_SELECTORS:
            el = container.select_one(sel)
            if el:
                date = el.get("datetime") or el.get_text(strip=True)
                break

        # URL
        link = container.select_one("a[href]")
        job_url = None
        if link:
            href = link.get("href", "")
            job_url = urljoin(page_url, href)

        jobs.append({
            "title": title,
            "company": company,
            "location": location,
            "date": date,
            "description": None,
            "url": job_url,
        })

    return jobs


# ─── Länk-lista: följ vidare till jobbannonser ────────────────────────────────

def find_job_links(html: str, page_url: str) -> list[str]:
    """
    Hittar länkar på sidan som troligen leder till jobbannonser,
    t.ex. /jobs/123, /karriar/titel, /lediga-tjanster/...
    """
    soup = BeautifulSoup(html, "lxml")
    base = urlparse(page_url)
    job_patterns = re.compile(
        r"/(job|jobs|jobb|karriar|career|careers|lediga|position|opening|vacancy|role)s?/",
        re.IGNORECASE,
    )
    seen: set[str] = set()
    links = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        full = urljoin(page_url, href)
        parsed = urlparse(full)
        if parsed.netloc != base.netloc:
            continue
        if full in seen:
            continue
        if job_patterns.search(parsed.path):
            seen.add(full)
            links.append(full)
    return links[:30]  # Max 30 underliggande sidor


# ─── Huvudlogik ───────────────────────────────────────────────────────────────

def scrape_url(url: str) -> list[dict]:
    """Skrapar en URL med JSON-LD och heuristik."""
    result = fetch_page(url)
    if result is None:
        return []
    html, final_url = result

    # Metod 1: JSON-LD
    jobs = extract_jsonld_jobs(html, final_url)
    if jobs:
        print(f"  JSON-LD: hittade {len(jobs)} annons(er)")
        return jobs

    # Metod 2: Heuristik
    jobs = extract_heuristic_jobs(html, final_url)
    if jobs:
        print(f"  Heuristik: hittade {len(jobs)} annons(er)")
        return jobs

    # Metod 3: Följ jobbankarlänkar en nivå ner
    links = find_job_links(html, final_url)
    if links:
        print(f"  Hittade {len(links)} jobbankarlänk(ar), följer dessa...")

    for link in links[:10]:
        result2 = fetch_page(link)
        if result2 is None:
            continue
        html2, url2 = result2
        j = extract_jsonld_jobs(html2, url2) or extract_heuristic_jobs(html2, url2)
        if j:
            jobs.extend(j)
        time.sleep(0.5)

    return jobs


def scrape_jobs(urls: list[str], delay: float = 1.5) -> list[dict]:
    all_jobs: list[dict] = []
    for i, url in enumerate(urls, 1):
        print(f"\n[{i}/{len(urls)}] {url}")
        jobs = scrape_url(url)
        for job in jobs:
            job["source_url"] = url
        print(f"  Totalt: {len(jobs)} annons(er)")
        all_jobs.extend(jobs)
        if i < len(urls):
            time.sleep(delay)
    return all_jobs


# ─── Utmatning ────────────────────────────────────────────────────────────────

def save_json(jobs: list[dict], filename: str) -> None:
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(
            {"scraped_at": datetime.now().isoformat(), "total": len(jobs), "jobs": jobs},
            f, ensure_ascii=False, indent=2,
        )
    print(f"\nSparade {len(jobs)} jobbannonser till {filename}")


def save_csv(jobs: list[dict], filename: str) -> None:
    if not jobs:
        return
    fields = ["title", "company", "location", "date", "description", "url", "source_url"]
    with open(filename, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(jobs)
    print(f"Sparade {len(jobs)} jobbannonser till {filename}")


def print_summary(jobs: list[dict]) -> None:
    print(f"\n{'═' * 60}")
    print(f"  SAMMANFATTNING: {len(jobs)} jobbannons(er) hittade")
    print(f"{'═' * 60}")
    for i, job in enumerate(jobs, 1):
        print(f"\n{i:3}. {job.get('title') or '–'}")
        print(f"     Företag : {job.get('company') or '–'}")
        print(f"     Plats   : {job.get('location') or '–'}")
        print(f"     Datum   : {job.get('date') or '–'}")
        desc = job.get("description") or ""
        if desc:
            print(f"     Beskr.  : {(desc[:197] + '…') if len(desc) > 200 else desc}")
        if job.get("url"):
            print(f"     Länk    : {job['url']}")


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Skrapa jobbannonser utan AI – använder JSON-LD och BeautifulSoup",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Exempel:
  python job_scraper_free.py https://jobs.lever.co/spotify
  python job_scraper_free.py https://site1.se/jobb https://site2.se/karriar
  python job_scraper_free.py --file urls.txt --output jobs.json --csv jobs.csv
        """,
    )
    parser.add_argument("urls", nargs="*", help="URL:er att skrapa")
    parser.add_argument("--file", "-f", metavar="FIL", help="Fil med URL:er (en per rad)")
    parser.add_argument("--output", "-o", default="jobs.json", help="JSON-utdatafil (standard: jobs.json)")
    parser.add_argument("--csv", metavar="FIL", help="Spara även som CSV")
    parser.add_argument("--delay", "-d", type=float, default=1.5, help="Sekunder mellan requests (standard: 1.5)")
    args = parser.parse_args()

    urls: list[str] = list(args.urls)
    if args.file:
        try:
            with open(args.file, encoding="utf-8") as f:
                urls.extend(l.strip() for l in f if l.strip() and not l.startswith("#"))
        except OSError as e:
            print(f"[FEL] {e}", file=sys.stderr)
            sys.exit(1)

    if not urls:
        parser.print_help()
        sys.exit(1)

    seen: set[str] = set()
    unique = [u for u in urls if u not in seen and not seen.add(u)]  # type: ignore

    print(f"Startar skrapning av {len(unique)} hemsida(or)…")
    jobs = scrape_jobs(unique, delay=args.delay)

    if jobs:
        save_json(jobs, args.output)
        if args.csv:
            save_csv(jobs, args.csv)
        print_summary(jobs)
    else:
        print("\nInga jobbannonser hittades.")
        print("Tips: Prova den AI-baserade versionen: python job_scraper.py <url>")


if __name__ == "__main__":
    main()
