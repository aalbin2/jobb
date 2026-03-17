#!/usr/bin/env python3
"""
Jobbannons-skrapare
Hämtar och sammanställer jobbannonser från en lista med hemsidor
med hjälp av Claude AI för intelligent extraktion av strukturerad data.

Användning:
  python job_scraper.py https://example.com/jobs https://foretag.se/karriar
  python job_scraper.py --file urls.txt --output jobs.json --csv jobs.csv
"""

import json
import csv
import time
import argparse
import sys
from datetime import datetime
from typing import Optional

import requests
import anthropic

# ─── HTTP-inställningar ────────────────────────────────────────────────────────

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "sv-SE,sv;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip, deflate, br",
}

# Trunkera HTML till max antal tecken för att hålla nere tokens
MAX_HTML_CHARS = 80_000


# ─── Sidhämtning ──────────────────────────────────────────────────────────────

def fetch_page(url: str, timeout: int = 30) -> Optional[str]:
    """Hämtar HTML-innehåll från en URL."""
    try:
        response = requests.get(url, headers=HEADERS, timeout=timeout)
        response.raise_for_status()
        # Försök detektera rätt encoding
        response.encoding = response.apparent_encoding or "utf-8"
        return response.text
    except requests.RequestException as e:
        print(f"  [FEL] Kunde inte hämta {url}: {e}", file=sys.stderr)
        return None


# ─── AI-baserad extraktion ────────────────────────────────────────────────────

EXTRACTION_PROMPT = """Du är ett verktyg för att extrahera jobbannonser från HTML-sidor.

Analysera följande HTML från {url} och extrahera ALLA jobbannonser du hittar.
En jobbannons kan vara en hel platsannons eller en länk till en annons i en lista.

För varje jobbannons, extrahera dessa fält:
- title: Jobbtiteln / befattningsnamnet
- company: Företagets namn (om det inte framgår, använd domännamnet från URL:en)
- location: Geografisk plats (stad, region eller land) – null om okänd
- date: Publiceringsdatum (t.ex. "2024-01-15" eller "15 januari 2024") – null om okänt
- description: Sammanfattning av jobbeskrivningen, max 500 tecken – null om saknas
- url: Direktlänk till jobbannonsen (absolut eller relativ) – null om saknas

Returnera ENBART ett giltigt JSON-objekt utan någon förklarande text, i exakt detta format:
{{
  "jobs": [
    {{
      "title": "...",
      "company": "...",
      "location": "...",
      "date": "...",
      "description": "...",
      "url": "..."
    }}
  ]
}}

Om inga jobbannonser finns på sidan, returnera: {{"jobs": []}}

HTML att analysera:
{html}"""


def extract_jobs_with_claude(
    html: str, url: str, client: anthropic.Anthropic
) -> list[dict]:
    """Använder Claude för att extrahera jobbannonser från HTML."""

    if len(html) > MAX_HTML_CHARS:
        html = html[:MAX_HTML_CHARS]
        print(f"  [INFO] HTML trunkerad till {MAX_HTML_CHARS:,} tecken")

    prompt = EXTRACTION_PROMPT.format(url=url, html=html)

    try:
        response = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=4096,
            messages=[{"role": "user", "content": prompt}],
        )

        text = response.content[0].text.strip()

        # Rensa bort eventuella markdown-kodblock
        if "```json" in text:
            text = text.split("```json")[1].split("```")[0].strip()
        elif "```" in text:
            text = text.split("```")[1].split("```")[0].strip()

        data = json.loads(text)
        jobs = data.get("jobs", [])

        # Normalisera relativa URL:er
        for job in jobs:
            if job.get("url") and not job["url"].startswith(("http://", "https://")):
                from urllib.parse import urljoin
                job["url"] = urljoin(url, job["url"])

        return jobs

    except json.JSONDecodeError as e:
        print(f"  [FEL] Ogiltigt JSON-svar från Claude: {e}", file=sys.stderr)
        return []
    except anthropic.APIError as e:
        print(f"  [FEL] Claude API-fel: {e}", file=sys.stderr)
        return []
    except (IndexError, KeyError) as e:
        print(f"  [FEL] Oväntat svarsformat: {e}", file=sys.stderr)
        return []


# ─── Huvudskrapningsfunktion ──────────────────────────────────────────────────

def scrape_jobs(urls: list[str], delay: float = 2.0) -> list[dict]:
    """Skrapar jobbannonser från en lista med URL:er."""
    client = anthropic.Anthropic()
    all_jobs: list[dict] = []

    for i, url in enumerate(urls, 1):
        print(f"\n[{i}/{len(urls)}] Hämtar: {url}")

        html = fetch_page(url)
        if html is None:
            continue

        print(f"  Hämtade {len(html):,} tecken – extraherar jobbannonser...")
        jobs = extract_jobs_with_claude(html, url, client)

        # Lägg till källinformation på varje annons
        for job in jobs:
            job["source_url"] = url

        print(f"  Hittade {len(jobs)} jobbannons(er)")
        all_jobs.extend(jobs)

        if i < len(urls):
            time.sleep(delay)

    return all_jobs


# ─── Utmatning ────────────────────────────────────────────────────────────────

def save_json(jobs: list[dict], filename: str) -> None:
    """Sparar jobbannonser till en JSON-fil."""
    output = {
        "scraped_at": datetime.now().isoformat(),
        "total": len(jobs),
        "jobs": jobs,
    }
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Sparade {len(jobs)} jobbannonser till {filename}")


def save_csv(jobs: list[dict], filename: str) -> None:
    """Sparar jobbannonser till en CSV-fil."""
    if not jobs:
        return
    fields = ["title", "company", "location", "date", "description", "url", "source_url"]
    with open(filename, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(jobs)
    print(f"Sparade {len(jobs)} jobbannonser till {filename}")


def print_summary(jobs: list[dict]) -> None:
    """Skriver ut en sammanfattning av alla hittade jobbannonser."""
    print(f"\n{'═' * 60}")
    print(f"  SAMMANFATTNING: {len(jobs)} jobbannons(er) hittade")
    print(f"{'═' * 60}")

    for i, job in enumerate(jobs, 1):
        title = job.get("title") or "Okänd titel"
        company = job.get("company") or "Okänt företag"
        location = job.get("location") or "Okänd plats"
        date = job.get("date") or "Okänt datum"
        desc = job.get("description") or ""
        link = job.get("url") or job.get("source_url") or ""

        print(f"\n{i:3}. {title}")
        print(f"     Företag : {company}")
        print(f"     Plats   : {location}")
        print(f"     Datum   : {date}")
        if desc:
            short = (desc[:197] + "…") if len(desc) > 200 else desc
            print(f"     Beskr.  : {short}")
        if link:
            print(f"     Länk    : {link}")


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Skrapa jobbannonser från hemsidor med Claude AI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Exempel:
  python job_scraper.py https://foretag.se/karriar
  python job_scraper.py https://site1.se/jobb https://site2.se/lediga-tjanster
  python job_scraper.py --file urls.txt --output resultat.json --csv resultat.csv
        """,
    )
    parser.add_argument(
        "urls",
        nargs="*",
        help="En eller flera URL:er till jobbsidor",
    )
    parser.add_argument(
        "--file", "-f",
        metavar="FIL",
        help="Textfil med URL:er (en per rad, rader som börjar med # ignoreras)",
    )
    parser.add_argument(
        "--output", "-o",
        default="jobs.json",
        metavar="FIL",
        help="Utdatafil i JSON-format (standard: jobs.json)",
    )
    parser.add_argument(
        "--csv",
        metavar="FIL",
        help="Spara även resultatet som CSV-fil",
    )
    parser.add_argument(
        "--delay", "-d",
        type=float,
        default=2.0,
        metavar="SEK",
        help="Väntetid i sekunder mellan varje request (standard: 2.0)",
    )
    parser.add_argument(
        "--no-summary",
        action="store_true",
        help="Skriv inte ut sammanfattningen i terminalen",
    )

    args = parser.parse_args()

    # Samla URL:er från argument och/eller fil
    urls: list[str] = list(args.urls)

    if args.file:
        try:
            with open(args.file, encoding="utf-8") as f:
                file_urls = [
                    line.strip()
                    for line in f
                    if line.strip() and not line.startswith("#")
                ]
            urls.extend(file_urls)
            print(f"Läste {len(file_urls)} URL:er från {args.file}")
        except OSError as e:
            print(f"[FEL] Kunde inte läsa {args.file}: {e}", file=sys.stderr)
            sys.exit(1)

    if not urls:
        parser.print_help()
        print("\n[FEL] Ange minst en URL.", file=sys.stderr)
        sys.exit(1)

    # Ta bort dubletter men behåll ordningen
    seen: set[str] = set()
    unique_urls = [u for u in urls if u not in seen and not seen.add(u)]  # type: ignore[func-returns-value]

    print(f"Startar skrapning av {len(unique_urls)} hemsida(or)…")
    jobs = scrape_jobs(unique_urls, delay=args.delay)

    if jobs:
        save_json(jobs, args.output)
        if args.csv:
            save_csv(jobs, args.csv)
        if not args.no_summary:
            print_summary(jobs)
    else:
        print("\nInga jobbannonser hittades.")


if __name__ == "__main__":
    main()
