#!/usr/bin/env python3
"""Fetch and filter rare-insect / entomology research feeds into data/articles.json.

A single feed that fails (PubMed often answers with an HTML block page) is
recorded and skipped. If the run collects no articles at all, the existing
data/articles.json is left untouched and the process exits 0 so a scheduled
build keeps the last good ledger.

Successful runs merge into that ledger instead of replacing it. Europe PMC
supplies older new-species and cryptic-insect papers so the archive still
reaches back to April 2026 after the cap is applied.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "articles.json"
USER_AGENT = "RarissimaBot/1.0 (+https://github.com/btzona/rarissima)"
TIMEOUT = 20
# Daily refresh merges into the file. The cap keeps the page bounded while
# reserving room for papers dated on or before April 2026.
HISTORY_CAP = 1000
HISTORY_FLOOR = datetime(2026, 4, 30, tzinfo=timezone.utc)
ARCHIVE_ORDERS = (
    "Coleoptera OR Lepidoptera OR Hymenoptera OR Diptera OR Hemiptera "
    "OR Orthoptera OR Odonata OR Trichoptera OR Neuroptera OR Blattodea "
    "OR Mantodea OR Phasmida OR Insecta"
)
DOI_RE = re.compile(r"(10\.\d{4,9}/[^\s\"<>]+)", re.I)
ORDER_IN_TITLE_RE = re.compile(
    r"\((?:[^)]*\b)?(?:Coleoptera|Lepidoptera|Hymenoptera|Diptera|Hemiptera|"
    r"Orthoptera|Odonata|Trichoptera|Neuroptera|Blattodea|Mantodea|Phasmida|"
    r"Insecta|Strepsiptera|Mecoptera|Psocodea|Thysanoptera|Plecoptera|"
    r"Ephemeroptera|Dermaptera|Zygentoma|Phasmatodea)\b",
    re.I,
)
# Archive queries match these words in abstracts too. A fungus or mite paper
# that only mentions an insect host is not part of the ledger.
NON_INSECT_SUBJECT_RE = re.compile(
    r"\b(fungi|fungus|fungal|acari|mite|mites|arachnid|spider|spiders|"
    r"nematode|nematodes|microsporid\w*|yeast|yeasts|bacterium|bacteria|bacterial|"
    r"oomycete)\b",
    re.I,
)

FEEDS = [
    {
        "id": "nature-entomology",
        "name": "Nature (Entomology)",
        "url": "https://www.nature.com/subjects/entomology.rss",
        "trust": "high",
    },
    {
        "id": "entomology-today",
        "name": "Entomology Today (ESA)",
        "url": "https://entomologytoday.org/feed/",
        "trust": "high",
    },
    {
        "id": "wiley-sysent",
        "name": "Systematic Entomology",
        "url": "https://resjournals.onlinelibrary.wiley.com/feed/13653113/most-recent",
        "trust": "high",
    },
    {
        "id": "sciencedaily-zoology",
        "name": "ScienceDaily Zoology",
        "url": "https://www.sciencedaily.com/rss/plants_animals/zoology.xml",
        "trust": "medium",
    },
    {
        "id": "sciencedaily-animals",
        "name": "ScienceDaily Animals",
        "url": "https://www.sciencedaily.com/rss/plants_animals/animals.xml",
        "trust": "medium",
    },
    {
        "id": "sciencedaily-ecology",
        "name": "ScienceDaily Ecology",
        "url": "https://www.sciencedaily.com/rss/plants_animals/ecology.xml",
        "trust": "medium",
    },
    {
        "id": "phys-plants-animals",
        "name": "Phys.org Plants & Animals",
        "url": "https://phys.org/rss-feed/biology-news/plants-and-animals/",
        "trust": "medium",
    },
    {
        "id": "phys-ecology",
        "name": "Phys.org Ecology",
        "url": "https://phys.org/rss-feed/biology-news/ecology/",
        "trust": "medium",
    },
    {
        "id": "frontiers-eco",
        "name": "Frontiers in Ecology and Evolution",
        "url": "https://www.frontiersin.org/journals/ecology-and-evolution/rss",
        "trust": "medium",
    },
]

# Rarity signals only. Journal words like "systematic" and "phylogenetic"
# are not enough: they tagged every Systematic Entomology citation.
RARE_PATTERNS = [
    r"\brare\b",
    r"\brarer\b",
    r"\brarissima\b",
    r"\bobscure\b",
    r"\bcryptic\b",
    r"\bundescribed\b",
    r"\bnew species\b",
    r"\bnovel species\b",
    r"\bsp\.?\s*nov\b",
    r"\bspec\.?\s*nov\b",
    r"\bnewly (?:discovered|described|identified|found)\b",
    r"\brediscover(?:ed|y|ies)?\b",
    r"\bendangered\b",
    r"\bextinct(?:ion)?\b",
    r"\bfirst record\b",
    r"\btype specimen\b",
    r"\bholotype\b",
    r"\bparatype\b",
    r"\bmicroendemic\b",
    r"\bendemic\b",
    r"\brelict\b",
    r"\bunseen for\b",
    r"\bafter \d+ years\b",
    r"\blost species\b",
    r"\bghost species\b",
    r"\bnew genus\b",
    r"\bnew family\b",
    r"\bnew tribe\b",
    r"\bspecies complex\b",
    r"\bmultiple species within\b",
    r"\bdark taxa\b",
]

# Must look insect / arthropod / entomology related for broader feeds
INSECT_PATTERNS = [
    r"\binsect\b",
    r"\binsects\b",
    r"\bentomolog",
    r"\bbeetle\b",
    r"\bbeetles\b",
    r"\bbutterfl",
    r"\bmoth\b",
    r"\bmoths\b",
    r"\bant\b",
    r"\bants\b",
    r"\bwasp\b",
    r"\bwasps\b",
    r"\bbee\b",
    r"\bbees\b",
    # Bare "fly"/"flies" also matches the verb ("a bird flies"). Count the
    # insect only in phrases where it is the noun.
    r"\b(?:fruit|house|hover|crane|robber|soldier|tsetse|blow|flesh|sand|drain|black)\s+fl(?:y|ies)\b",
    r"\bfl(?:y|ies)'",
    r"\b(?:a|an|the|of|in)\s+flies\b",
    r"\b(?:a|an|the)\s+fly\b",
    r"\bfly\s+(?:larva|larvae|species|genus)\b",
    r"\bwormlion\s+fly\b",
    r"\bdragonfl",
    r"\bdamselfl",
    r"\bcicada\b",
    r"\baphid\b",
    r"\bweevil\b",
    r"\blarva\b",
    r"\blarvae\b",
    r"\barthropod",
    r"\bcoleoptera\b",
    r"\blepidoptera\b",
    r"\bhymenoptera\b",
    r"\bdiptera\b",
    r"\bhemiptera\b",
    r"\borthoptera\b",
    r"\bodonata\b",
    r"\btrichoptera\b",
    r"\bneuroptera\b",
    r"\bblattodea\b",
    r"\bmantodea\b",
    r"\bphasmida\b",
    r"\bsiphonaptera\b",
    r"\bthysanoptera\b",
    r"\bplecoptera\b",
    r"\bephemeroptera\b",
    r"\bpollinator",
    r"\bhexapod",
    r"\btermite\b",
    r"\bcockroach\b",
    r"\bgrasshopper\b",
    r"\bcricket\b",
    r"\bpraying mantis\b",
    r"\bstick insect\b",
    r"\bmayfly\b",
    r"\bstonefly\b",
    r"\bcaddisfly\b",
    r"\blacewing\b",
    r"\bflea\b",
    r"\blouse\b",
    r"\blices\b",
    r"\btrue bug\b",
    r"\bspringtail\b",
    r"\bcollembola\b",
    r"\bheteroptera\b",
    r"\bhomoptera\b",
    r"\bcaterpillar\b",
    r"\bjuvenile hormone\b",
    r"\becdysone\b",
    r"\bpancrustacean\b",
    r"\bfulgoromorpha\b",
    r"\bhesperiinae\b",
    r"\bmosquito(?:e)?s?\b",
    r"\blarval\b",
    r"\bdipteran\b",
    r"\bhemipteran\b",
    r"\bcoleopteran\b",
    r"\blepidopteran\b",
    r"\bhymenopteran\b",
    r"\borthopteran\b",
    r"\bmonarchs?\b",
    r"\bmealybugs?\b",
    r"\bwhiteflies\b",
    r"\bwhitefly\b",
    r"\bthrips\b",
    r"\bpsyllids?\b",
    r"\bbark beetles?\b",
    r"\bfireflies\b",
    r"\bfirefly\b",
    r"\bwireworms?\b",
]

# Soft demote / exclude obvious non-targets from broad feeds
EXCLUDE_PATTERNS = [
    r"\bdinosaur\b",
    r"\bbird\b",
    r"\bmammal\b",
    r"\bwhale\b",
    r"\bshark\b",
    r"\bfish\b",
    r"\breptile\b",
    r"\bamphibian\b",
    r"\bfrog\b",
    r"\bturtle\b",
    r"\bcrocodile\b",
    r"\bsnake\b",
    r"\blizard\b",
    r"\bmonkey\b",
    r"\bape\b",
    r"\bchimpanzee\b",
    r"\bgorilla\b",
    r"\belephant\b",
    r"\btiger\b",
    r"\blion\b",
    r"\bbear\b",
    r"\bwolf\b",
    r"\bdog\b",
    r"\bcat\b",
    r"\bcattle\b",
    r"\bpig\b",
    r"\bchicken\b",
    r"\bhuman genome\b",
    r"\bcovid\b",
    r"\bsars-cov\b",
    r"\binfluenza\b",
]

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "dc": "http://purl.org/dc/elements/1.1/",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "media": "http://search.yahoo.com/mrss/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rss": "http://purl.org/rss/1.0/",
}


def compile_list(patterns: list[str]) -> list[re.Pattern]:
    return [re.compile(p, re.I) for p in patterns]


RARE_RE = compile_list(RARE_PATTERNS)
INSECT_RE = compile_list(INSECT_PATTERNS)
EXCLUDE_RE = compile_list(EXCLUDE_PATTERNS)

# Binomial-ish Latin names: Genus species (optional subspecies)
BINOMIAL_RE = re.compile(
    r"\b([A-Z][a-z]+(?:\s+\([A-Z][a-z]+\))?\s+[a-z]{3,}(?:\s+[a-z]{3,})?)\b"
)
COMMON_FALSE_BINOMIAL = {
    "Science Daily",
    "New York",
    "United States",
    "North America",
    "South America",
    "East Asia",
    "West Africa",
    "New Guinea",
    "Costa Rica",
    "Puerto Rico",
    "Hong Kong",
    "New Zealand",
    "South Africa",
    "Open Access",
    "Early View",
    "Table Contents",
}


def strip_html(text: str) -> str:
    if not text:
        return ""
    text = html.unescape(text)
    text = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", text)
    text = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def truncate(text: str, n: int = 280) -> str:
    text = text.strip()
    if len(text) <= n:
        return text
    cut = text[: n - 1].rsplit(" ", 1)[0]
    return cut.rstrip(".,;:") + "…"


def fetch_url(url: str) -> tuple[bytes | None, str | None]:
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as resp:
            return resp.read(), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def local_text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    # Prefer text+tail concatenated from element tree for nested HTML summaries
    parts: list[str] = []
    if el.text:
        parts.append(el.text)
    for child in el:
        parts.append(ET.tostring(child, encoding="unicode", method="xml"))
    if el.tail:
        parts.append(el.tail)
    return strip_html("".join(parts))


def find_text(parent: ET.Element, paths: list[str]) -> str:
    for path in paths:
        el = parent.find(path, NS)
        if el is not None:
            t = local_text(el) if list(el) else strip_html((el.text or "") + (el.tail or ""))
            if not t and el.text:
                t = strip_html(el.text)
            if t:
                return t
        # also try without namespace for common tags
        tag = path.split("}")[-1].split("/")[-1]
        for child in parent:
            if child.tag == tag or child.tag.endswith("}" + tag):
                t = strip_html("".join(child.itertext()))
                if t:
                    return t
    return ""


def parse_date(raw: str) -> str | None:
    if not raw:
        return None
    raw = raw.strip()
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        pass
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            s = raw.replace("Z", "+0000") if fmt.endswith("%z") and raw.endswith("Z") else raw
            if fmt.endswith("%z") and re.search(r"[+-]\d{2}:\d{2}$", s):
                s = s[:-3] + s[-2:]
            dt = datetime.strptime(s[: len(raw)], fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat()
        except Exception:
            continue
    # ISO loose
    m = re.match(r"(\d{4}-\d{2}-\d{2})", raw)
    if m:
        return f"{m.group(1)}T00:00:00+00:00"
    return None


def article_id(url: str, title: str) -> str:
    base = (url or title).strip().lower()
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def score_item(title: str, summary: str, source_id: str, trust: str) -> tuple[int, bool, bool]:
    blob = f"{title} {summary}"
    rare = any(r.search(blob) for r in RARE_RE)
    insect = any(r.search(blob) for r in INSECT_RE)
    excluded = any(r.search(blob) for r in EXCLUDE_RE)

    specialty = source_id in {"nature-entomology", "entomology-today", "wiley-sysent"}

    score = 0
    if rare:
        score += 40
    if insect:
        score += 25
    if specialty:
        score += 10
    if trust == "high":
        score += 5
    if excluded and not insect:
        score -= 30

    # Specialty feeds are not an insect check. A journal can still publish
    # corrections, career notes, or a paper on harvestmen.
    is_rare = rare and insect
    is_ento = insect

    return score, is_rare, is_ento


LATIN_EPITHET_RE = re.compile(
    r"(us|um|ae|ii|ensis|anum|ana|ata|osa|ica|ella|inus|atus|orum|arum|alis|iana|yi|iae|a|is|i)$",
    re.I,
)
NOT_EPITHET = {
    "species", "and", "the", "of", "from", "with", "was", "are", "has", "have",
    "that", "this", "for", "its", "his", "her", "may", "could", "area", "asia",
    "china", "india", "data", "media", "extra", "via", "bacteria", "fauna",
    "flora", "larva", "pupa", "antenna", "idea", "delta", "alpha", "beta",
    "genus", "subgenus", "virus", "thus", "plus", "versus", "status", "focus",
    "group", "complex", "relationships", "indicates", "reveals", "shows",
}
GENUS_BLOCK = {
    "The", "This", "These", "Those", "From", "With", "After", "Before", "During",
    "Using", "Based", "Open", "Early", "Royal", "Journal", "Nature", "Science",
    "Frontiers", "Systematic", "Entomology", "September", "October", "November",
    "December", "January", "February", "March", "April", "August", "June", "July",
    "Research", "How", "Watch", "Insect", "One", "False", "New", "South", "North",
    "East", "West", "United", "Tribal", "Genetic", "Molecular", "Global", "First",
    "Late", "Recent", "Two", "Three", "Four", "Five",
}


def detect_species(text: str) -> list[str]:
    """Binomials that look like scientific names, not sentence openings."""
    found: list[str] = []
    for m in BINOMIAL_RE.finditer(text or ""):
        words = m.group(1).split()
        if len(words) < 2:
            continue
        genus, epithet = words[0], words[1].strip(".,;:")
        name = f"{genus} {epithet}"
        if name in COMMON_FALSE_BINOMIAL or genus in GENUS_BLOCK:
            continue
        if not re.fullmatch(r"[A-Z][a-z]{2,}", genus):
            continue
        if not re.fullmatch(r"[a-z]{3,}", epithet):
            continue
        if epithet in NOT_EPITHET or not LATIN_EPITHET_RE.search(epithet):
            continue
        if name not in found:
            found.append(name)
        if len(found) >= 4:
            break
    return found


def parse_rss_items(root: ET.Element) -> list[dict]:
    items: list[dict] = []
    # RSS 2.0
    for item in root.findall("./channel/item"):
        title = find_text(item, ["title"])
        link = find_text(item, ["link"])
        if not link:
            # sometimes link is attribute-less empty and guid is url
            guid = item.find("guid")
            if guid is not None and (guid.get("isPermaLink") == "true" or (guid.text or "").startswith("http")):
                link = (guid.text or "").strip()
        summary = find_text(
            item,
            [
                "description",
                "content:encoded",
                "{http://purl.org/rss/1.0/modules/content/}encoded",
                "summary",
            ],
        )
        # dc:date or pubDate
        date_raw = find_text(item, ["pubDate", "dc:date", "{http://purl.org/dc/elements/1.1/}date", "date"])
        items.append({"title": title, "link": link, "summary": summary, "date_raw": date_raw})

    # Atom
    for entry in root.findall("./{http://www.w3.org/2005/Atom}entry") + root.findall("./entry"):
        title = find_text(entry, ["{http://www.w3.org/2005/Atom}title", "title"])
        link = ""
        for link_el in list(entry):
            if link_el.tag.endswith("link"):
                href = link_el.get("href") or ""
                rel = link_el.get("rel", "alternate")
                if href and rel in ("alternate", None, ""):
                    link = href
                    break
        if not link:
            link = find_text(entry, ["{http://www.w3.org/2005/Atom}id", "id"])
        summary = find_text(
            entry,
            [
                "{http://www.w3.org/2005/Atom}summary",
                "{http://www.w3.org/2005/Atom}content",
                "summary",
                "content",
            ],
        )
        date_raw = find_text(
            entry,
            [
                "{http://www.w3.org/2005/Atom}updated",
                "{http://www.w3.org/2005/Atom}published",
                "updated",
                "published",
            ],
        )
        items.append({"title": title, "link": link, "summary": summary, "date_raw": date_raw})

    # RDF RSS 1.0
    for item in root.findall(".//{http://purl.org/rss/1.0/}item"):
        title = find_text(item, ["{http://purl.org/rss/1.0/}title", "title"])
        link = find_text(item, ["{http://purl.org/rss/1.0/}link", "link"])
        summary = find_text(item, ["{http://purl.org/rss/1.0/}description", "description"])
        date_raw = find_text(item, ["{http://purl.org/dc/elements/1.1/}date", "date"])
        items.append({"title": title, "link": link, "summary": summary, "date_raw": date_raw})

    return items


def fetch_pubmed_items(limit: int = 20) -> tuple[list[dict], str | None]:
    """Pull recent PubMed hits for rare/cryptic/new insect species via eutils."""
    term = (
        "(new species[Title] OR rediscovered[Title] OR cryptic[Title] OR "
        "undescribed[Title] OR endangered[Title] OR \"first record\"[Title]) AND "
        "(insect OR Insecta OR Coleoptera OR Lepidoptera OR Hymenoptera OR Diptera "
        "OR Hemiptera OR Orthoptera OR Odonata OR entomology)"
    )
    search_url = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
        f"?db=pubmed&term={urllib.request.quote(term)}"
        f"&retmax={limit}&retmode=xml&sort=date"
    )
    raw, err = fetch_url(search_url)
    if err or not raw:
        return [], err or "empty PubMed search"
    head = raw[:120].lstrip().lower()
    if head.startswith(b"<!doctype") or head.startswith(b"<html"):
        return [], "PubMed eutils blocked or returned HTML (IP rate limit)"
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        return [], f"PubMed parse: {exc}"
    ids = [el.text for el in root.findall(".//Id") if el.text]
    if not ids:
        return [], "no PubMed ids"
    # polite pause
    time.sleep(0.35)
    fetch_url_s = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
        f"?db=pubmed&id={','.join(ids)}&retmode=xml"
    )
    raw2, err2 = fetch_url(fetch_url_s)
    if err2 or not raw2:
        return [], err2 or "empty PubMed summary"
    try:
        sroot = ET.fromstring(raw2)
    except ET.ParseError as exc:
        return [], f"PubMed summary parse: {exc}"

    items: list[dict] = []
    for doc in sroot.findall("./DocSum"):
        pmid = None
        title = ""
        source = ""
        pubdate = ""
        for item in doc.findall("./Item"):
            name = item.get("Name")
            if name == "PubDate":
                pubdate = (item.text or "").strip()
            elif name == "Source":
                source = (item.text or "").strip()
            elif name == "Title":
                title = strip_html(item.text or "")
            elif name == "ArticleIds":
                for sub in item.findall("./Item"):
                    if sub.get("Name") == "pubmed":
                        pmid = (sub.text or "").strip()
        if not pmid:
            id_el = doc.find("./Id")
            pmid = id_el.text if id_el is not None else None
        if not title or not pmid:
            continue
        link = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        # Normalize date like "2026 Sep" or "2026 Sep 12"
        date_iso = None
        m = re.match(r"(\d{4})\s+([A-Za-z]{3})\s*(\d{1,2})?", pubdate)
        if m:
            months = {
                "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
                "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
            }
            y, mon, d = int(m.group(1)), months.get(m.group(2), 1), int(m.group(3) or 1)
            try:
                date_iso = datetime(y, mon, d, tzinfo=timezone.utc).isoformat()
            except ValueError:
                date_iso = f"{y:04d}-{mon:02d}-01T00:00:00+00:00"
        elif re.match(r"^\d{4}$", pubdate):
            date_iso = f"{pubdate}-01-01T00:00:00+00:00"
        items.append(
            {
                "title": title.rstrip("."),
                "link": link,
                "summary": "",
                "date_raw": pubdate,
                "date": date_iso,
                "source": "PubMed",
                "source_id": "pubmed",
            }
        )
    return items, None


def extract_doi(text: str) -> str | None:
    if not text:
        return None
    match = DOI_RE.search(text)
    if not match:
        return None
    return match.group(1).rstrip(".,);]").lower()


def title_key(title: str) -> str:
    text = strip_html(title).lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def canonical_keys(article: dict) -> list[str]:
    keys: list[str] = []
    doi = extract_doi(article.get("link") or "")
    if doi:
        keys.append("doi:" + doi)
    title = title_key(article.get("title") or "")
    if len(title) >= 12:
        keys.append("title:" + title)
    if not keys:
        keys.append("id:" + (article.get("id") or article.get("link") or ""))
    return keys


def article_timestamp(article: dict) -> float:
    raw = article.get("date") or ""
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return 0.0


def history_sort_key(article: dict) -> tuple:
    return (
        -article_timestamp(article),
        0 if article.get("rare") else 1,
        -(article.get("score") or 0),
    )


def publication_date(raw: str) -> str | None:
    raw = (raw or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return f"{raw}T00:00:00+00:00"
    if re.fullmatch(r"\d{4}-\d{2}", raw):
        return f"{raw}-01T00:00:00+00:00"
    if re.fullmatch(r"\d{4}", raw):
        return f"{raw}-01-01T00:00:00+00:00"
    return parse_date(raw)


def prefer_article(old: dict, new: dict) -> dict:
    """Keep the fuller record when the same paper arrives from two sources."""
    chosen = dict(old)
    if len(new.get("summary") or "") > len(old.get("summary") or ""):
        chosen["summary"] = new.get("summary") or ""
    if new.get("date") and not old.get("date"):
        chosen["date"] = new["date"]
    if new.get("rare") or old.get("rare"):
        chosen["rare"] = True
    chosen["score"] = max(int(old.get("score") or 0), int(new.get("score") or 0))
    new_doi = extract_doi(new.get("link") or "")
    old_doi = extract_doi(old.get("link") or "")
    if new_doi and not old_doi:
        chosen["link"] = f"https://doi.org/{new_doi}"
        chosen["id"] = article_id(chosen["link"], chosen.get("title") or "")
    if not chosen.get("species") and new.get("species"):
        chosen["species"] = new["species"]
    if (new.get("source") or "") and (old.get("source") in {None, "", "Europe PMC"}):
        chosen["source"] = new["source"]
        chosen["source_id"] = new.get("source_id") or chosen.get("source_id")
    return chosen


def load_previous_articles() -> list[dict]:
    if not OUT.exists():
        return []
    try:
        previous = json.loads(OUT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    articles = previous.get("articles") if isinstance(previous, dict) else None
    if not isinstance(articles, list):
        return []
    return [item for item in articles if isinstance(item, dict)]


def merge_articles(previous: list[dict], fresh: list[dict]) -> list[dict]:
    records: list[dict] = []
    index: dict[str, int] = {}

    def add(article: dict) -> None:
        keys = canonical_keys(article)
        found = next((index[key] for key in keys if key in index), None)
        if found is None:
            records.append(dict(article))
            found = len(records) - 1
        else:
            records[found] = prefer_article(records[found], article)
        for key in keys:
            index[key] = found

    for article in list(previous) + list(fresh):
        if (article.get("title") or "").strip() and str(article.get("link") or "").startswith("http"):
            add(article)
    return records


def journal_name(rec: dict) -> str:
    info = rec.get("journalInfo") or {}
    journal = info.get("journal") if isinstance(info, dict) else None
    name = ""
    if isinstance(journal, dict):
        name = journal.get("title") or journal.get("medlineAbbreviation") or ""
    name = strip_html(str(name)).strip()
    return name or "Europe PMC"


MICROBE_JOURNAL_RE = re.compile(r"microbiol|mycolog|mycobiol|parasitolog|fungal biology", re.I)


SITE_URL = "https://btzona.github.io/rarissima"

NEWS_SOURCE_IDS = {
    "entomology-today",
    "sciencedaily-zoology",
    "sciencedaily-animals",
    "sciencedaily-ecology",
    "phys-plants-animals",
    "phys-ecology",
    "frontiers-eco",
}

BOILERPLATE_RE = re.compile(
    r"(issue information|author correction|retraction note|\bcorrigend|\berratum\b|"
    r"standout early career|early career professional|into an entomologist|"
    r"found (?:her|his|their) calling|running entomology societ|entomology societies|"
    r"neurodiversity in entomology|station life|software engineers|"
    r"harms to u\.?s\. science|parachute science|ipm lecture|"
    r"how one entomologist|got (?:his|her|their) start|"
    r"grandfather(?:'|’)s farm|early interest in (?:agriculture|entomology))",
    re.I,
)
ARACHNID_RE = re.compile(
    r"\b(scorpions?|spiders?|mites?|ticks?|harvestmen|harvestman|opiliones|"
    r"araneae|acari|ixodida|varroa|haemaphysalis|ixodes|rhipicephalus)\b",
    re.I,
)
PEST_NEWS_RE = re.compile(
    r"\b(poultry|livestock feed|insect farming|lanternfl\w*|spotted-wing|"
    r"pest removal|pest outbreak|screwworm|blueberry roots|eating bugs|"
    r"invasive (?:asian )?(?:mantis|mantises|species)|vacuum shows potential)\b",
    re.I,
)
TAXONOMIC_RE = re.compile(
    r"\b(new species|sp\.?\s*nov|new genus|first record|cryptic|phylogen|revision)\b",
    re.I,
)
INSECT_CLADE_RE = re.compile(r"\b[A-Z][a-z]{3,}(?:inae|ini)\b")
# A headline whose subject is a microbe stays out unless the headline also
# names the insect. Wolbachia in a butterfly paper, or a wireworm bacteriome,
# is insect research. "How bacterial flagella synchronize" is not.
MICROBE_SUBJECT_RE = re.compile(
    r"\b(bacterium|bacteria|bacterial|bacteriome\w*|microbe|microbes|microbial|"
    r"flagell\w*|virus|viruses|viral)\b",
    re.I,
)


def insect_signal(text: str, *, binomial: bool = True) -> bool:
    if any(pattern.search(text) for pattern in INSECT_RE):
        return True
    if ORDER_IN_TITLE_RE.search(text):
        return True
    if INSECT_CLADE_RE.search(text):
        return True
    return bool(binomial and detect_species(text))


def clean_title(title: str) -> str:
    text = strip_html(title or "")
    text = text.replace("\u00a0", " ")
    # An English title run straight into its translation: "polyphylyOsynliga…"
    split = re.search(r"(?<=[a-z])(?=[A-Z][a-z].{24,}$)", text)
    if split:
        text = text[: split.start()]
    text = re.sub(r"\s+[†‡]+$", "", text)
    text = re.sub(r"\s+([,;:.])", r"\1", text)
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text


def clean_summary(summary: str) -> str:
    raw = summary or ""
    raw = re.split(r"\s*\"?\s*data-image-caption=", raw, maxsplit=1)[0]
    raw = re.sub(r"(?i)\s*<caption:[^>]*>", " ", raw)
    text = strip_html(raw)
    text = re.split(r"\(Photo by ", text, maxsplit=1)[0].strip(" \"")
    text = re.sub(r"\s+([,;:.])", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    if re.fullmatch(r"(Europe PMC|PubMed)( record(?: via [^.]*)?\.?)?", text, re.I):
        return ""
    if re.search(r"Volume\s+\d+,\s*Issue\s+\d+", text) and len(text) < 160:
        return ""
    if re.match(r"^\(?Photo by ", text):
        return ""
    # A feed sometimes ships only the picture caption.
    if re.search(r"\bsuch as this one\b", text, re.I) and not re.search(
        r"\b(study|species|found|shows|reveals|research)\b", text, re.I
    ):
        return ""
    return truncate(text, 320)


def crossref_date(link: str) -> str | None:
    doi = extract_doi(link or "")
    if not doi:
        return None
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None
    issued = ((payload.get("message") or {}).get("issued") or {}).get("date-parts") or []
    if not issued or not issued[0]:
        return None
    parts = issued[0]
    year = int(parts[0])
    month = int(parts[1]) if len(parts) > 1 else 1
    day = int(parts[2]) if len(parts) > 2 else 1
    try:
        return datetime(year, month, day, tzinfo=timezone.utc).isoformat()
    except ValueError:
        return f"{year:04d}-{month:02d}-01T00:00:00+00:00"


def polish_article(article: dict) -> dict:
    item = dict(article)
    item["title"] = clean_title(item.get("title") or "")
    item["summary"] = clean_summary(item.get("summary") or "")
    if not item.get("date"):
        item["date"] = crossref_date(item.get("link") or "")
    blob = f"{item['title']} {item['summary']}"
    insect = insect_signal(blob)
    item["species"] = detect_species(blob)
    item["rare"] = bool(insect and any(pattern.search(blob) for pattern in RARE_RE))
    return item


def article_kept(article: dict) -> bool:
    """True when the item is insect research rather than news, career, or another taxon."""
    title = article.get("title") or ""
    summary = article.get("summary") or ""
    blob = f"{title} {summary}"
    if len(title) < 8 or not str(article.get("link") or "").startswith("http"):
        return False
    if BOILERPLATE_RE.search(blob):
        return False
    # Reviewed out of the 23 Dec 2026 refresh. Match the headline only, so a
    # later roundup or primer with a different title is not dropped by this rule.
    if re.fullmatch(
        r"The Best of 2026 on Entomology Today|"
        r"Getting to Know What You Catch: An Insect Collection Primer",
        title.strip(),
        re.I,
    ):
        return False
    # A bird, mammal, or arachnid in the headline is the subject. A Latin
    # name of that animal, or the verb "flies", does not make it an insect
    # paper. An insect named alongside it ("beetles in bird nests") still stays.
    title_insect = insect_signal(title, binomial=False)
    other_animal = ARACHNID_RE.search(title) or any(pattern.search(title) for pattern in EXCLUDE_RE)
    if other_animal and not title_insect:
        return False
    if (
        article.get("source_id") in NEWS_SOURCE_IDS
        and PEST_NEWS_RE.search(blob)
        and not TAXONOMIC_RE.search(title)
    ):
        return False
    if re.search(r"fungus beetles?", title, re.I):
        return True
    # A passing insect word in the deck, or the verb "fly", must not keep a
    # bacteria story. Insect-microbe papers name the insect in the title.
    if MICROBE_SUBJECT_RE.search(title) and not insect_signal(title):
        return False
    if article.get("source_id") in NEWS_SOURCE_IDS:
        # A passing mention in the deck is not enough when the headline is about
        # crops, livestock, or something other than the insect.
        if insect_signal(title, binomial=False):
            return True
        if re.search(r"\b(plant|plants|strawberry|sheep|sperm|fertilization)\b", title, re.I):
            return False
        return bool(
            re.search(
                r"\b(ants?|bees?|wasps?|beetles?|butterfl\w*|moths?|mosquito(?:e)?s?|"
                r"fireflies|firefly|fruit\s+fl(?:y|ies)|house\s+fl(?:y|ies))\b",
                summary,
                re.I,
            )
        )
    if not insect_signal(blob):
        return False
    return True


def archive_is_insect(article: dict) -> bool:
    """Europe PMC hits must describe an insect, not a microbe or mite that uses one as a host."""
    if article.get("source_id") != "europepmc":
        return True
    title = article.get("title") or ""
    if re.search(r"fungus beetles?", title, re.I):
        return True
    if NON_INSECT_SUBJECT_RE.search(title):
        return False
    # A microbiology or mycology journal is in range only when the title's
    # taxon is itself an insect order, not a yeast or bacterium cultured from one.
    if MICROBE_JOURNAL_RE.search(article.get("source") or "") and not ORDER_IN_TITLE_RE.search(title):
        return False
    if ORDER_IN_TITLE_RE.search(title) or any(pattern.search(title) for pattern in INSECT_RE):
        return True
    blob = f"{title} {article.get('summary') or ''}"
    return any(pattern.search(blob) for pattern in INSECT_RE)


def cap_history(items: list[dict]) -> list[dict]:
    """Bound the ledger without letting the shelf stop short of April 2026."""
    cleaned: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        polished = polish_article(item)
        if not article_kept(polished):
            continue
        if polished.get("source_id") == "europepmc" and not archive_is_insect(polished):
            continue
        cleaned.append(polished)
    items = cleaned
    items.sort(key=history_sort_key)
    if len(items) <= HISTORY_CAP:
        return items
    floor_ts = HISTORY_FLOOR.timestamp()
    early = [item for item in items if 0 < article_timestamp(item) <= floor_ts]
    early_keep = early[:36]
    kept = {id(item) for item in early_keep}
    rest = [item for item in items if id(item) not in kept]
    selected = early_keep + rest[: max(0, HISTORY_CAP - len(early_keep))]
    selected.sort(key=history_sort_key)
    return selected


def archive_month_spans() -> list[tuple[str, str]]:
    spans: list[tuple[str, str]] = []
    for month in range(1, 10):
        start = f"2026-{month:02d}-01"
        if month == 2:
            end = "2026-02-28"
        elif month in {4, 6, 9}:
            end = f"2026-{month:02d}-30"
        else:
            end = f"2026-{month:02d}-31"
        spans.append((start, end))
    spans.append(("2026-10-01", "2026-10-16"))
    return spans


def europepmc_record(rec: dict) -> dict | None:
    title = strip_html(rec.get("title") or "").strip().rstrip(".")
    if len(title) < 12:
        return None
    doi = extract_doi(rec.get("doi") or "")
    pmid = str(rec.get("pmid") or "").strip()
    if doi:
        link = f"https://doi.org/{doi}"
    elif pmid:
        link = f"https://europepmc.org/article/MED/{pmid}"
    else:
        return None
    summary = clean_summary(rec.get("abstractText") or "")
    journal = journal_name(rec)
    date_iso = publication_date(rec.get("firstPublicationDate") or rec.get("pubYear") or "")
    score, is_rare, is_ento = score_item(title, summary, "europepmc", "high")
    blob = f"{title} {summary}".lower()
    if "new species" in blob or "sp. nov" in blob or "new genus" in blob:
        is_rare = True
        is_ento = True
    if not is_ento and not is_rare:
        return None
    return {
        "id": article_id(link, title),
        "title": title,
        "link": link,
        "summary": summary,
        "source": journal[:72],
        "source_id": "europepmc",
        "date": date_iso,
        "score": max(score, 50 if is_rare else score),
        "rare": is_rare,
        "species": detect_species(f"{title} {summary}"),
    }


def europepmc_search(query: str, page_size: int = 15) -> tuple[list[dict], str | None]:
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode(
        {
            "query": query,
            "format": "json",
            "pageSize": str(page_size),
            "resultType": "core",
            "sort": "P_PDATE_D desc",
        }
    )
    raw, err = fetch_url(url)
    if err or not raw:
        return [], err or "empty Europe PMC response"
    head = raw[:160].lstrip().lower()
    if head.startswith(b"<!doctype") or head.startswith(b"<html"):
        return [], "Europe PMC returned HTML"
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [], f"Europe PMC parse: {exc}"
    results = (payload.get("resultList") or {}).get("result") or []
    if isinstance(results, dict):
        results = [results]
    articles: list[dict] = []
    for rec in results:
        if not isinstance(rec, dict):
            continue
        article = europepmc_record(rec)
        if article:
            articles.append(article)
    return articles, None


def fetch_europepmc_archive() -> tuple[list[dict], str | None]:
    """Older new-species and cryptic insect papers, one slice per month."""
    found: list[dict] = []
    seen: set[str] = set()
    errors: list[str] = []
    orders = ARCHIVE_ORDERS
    for start, end in archive_month_spans():
        query = (
            f'TITLE:"new species" AND ({orders}) '
            f"AND FIRST_PDATE:[{start} TO {end}]"
        )
        batch, err = europepmc_search(query, page_size=12)
        label = start[:7]
        if err:
            errors.append(f"{label}: {err}")
            print(f"  FAIL {label}: {err}")
            continue
        added = 0
        for article in batch:
            if article["link"] in seen:
                continue
            seen.add(article["link"])
            found.append(article)
            added += 1
        print(f"  {label}: {added} kept")
        time.sleep(0.2)

    broad = (
        f'(TITLE:cryptic OR TITLE:undescribed OR TITLE:rediscovered OR TITLE:"new genus" '
        f'OR TITLE:"sp. nov") AND ({orders}) '
        f"AND FIRST_PDATE:[2026-01-01 TO 2026-10-16]"
    )
    batch, err = europepmc_search(broad, page_size=25)
    if err:
        errors.append(f"broader: {err}")
        print(f"  FAIL broader query: {err}")
    else:
        added = 0
        for article in batch:
            if article["link"] in seen:
                continue
            seen.add(article["link"])
            found.append(article)
            added += 1
        print(f"  broader taxonomic query: {added} kept")
    warning = "; ".join(errors[:4]) if errors else None
    return found, warning


def rfc822(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S %z")


def write_distribution(payload: dict) -> None:
    """RSS, sitemap, and robots for the public site. Paths stay root-relative in the HTML."""
    root = ROOT
    articles = payload.get("articles") or []
    channel = [
        "<?xml version=\"1.0\" encoding=\"utf-8\"?>",
        "<rss version=\"2.0\">",
        "<channel>",
        "<title>Rarissima</title>",
        "<link>" + SITE_URL + "/</link>",
        "<description>Rare, cryptic, rediscovered, and newly described insect research.</description>",
        "<language>en</language>",
    ]
    for article in articles[:100]:
        anchor = SITE_URL + "/#a-" + str(article.get("id") or "")
        title = html.escape(article.get("title") or "")
        summary = html.escape(article.get("summary") or "")
        original = html.escape(article.get("link") or "")
        description = summary
        if original:
            description = (description + " " if description else "") + "Original: " + original
        channel.append("<item>")
        channel.append(f"<title>{title}</title>")
        channel.append(f"<link>{html.escape(anchor)}</link>")
        channel.append(f"<guid isPermaLink=\"true\">{html.escape(anchor)}</guid>")
        if description:
            channel.append(f"<description>{description}</description>")
        published = rfc822(article.get("date"))
        if published:
            channel.append(f"<pubDate>{published}</pubDate>")
        channel.append("</item>")
    channel.append("</channel></rss>")
    (root / "rss.xml").write_text("\n".join(channel) + "\n", encoding="utf-8")

    urls = [SITE_URL + "/", SITE_URL + "/about.html"]
    body = [
        "<?xml version=\"1.0\" encoding=\"utf-8\"?>",
        "<urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">",
    ]
    for loc in urls:
        body.append(f"<url><loc>{loc}</loc></url>")
    body.append("</urlset>")
    (root / "sitemap.xml").write_text("\n".join(body) + "\n", encoding="utf-8")
    (root / "robots.txt").write_text(
        "User-agent: *\nAllow: /\n\nSitemap: " + SITE_URL + "/sitemap.xml\n",
        encoding="utf-8",
    )


def write_ledger(payload: dict) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_distribution(payload)


def polish_only() -> int:
    if not OUT.exists():
        print(f"No ledger at {OUT}")
        return 1
    raw = json.loads(OUT.read_text(encoding="utf-8"))
    previous = raw.get("articles") if isinstance(raw, dict) else []
    selected = cap_history(previous if isinstance(previous, list) else [])
    now = datetime.now(timezone.utc).isoformat()
    dated = [article["date"] for article in selected if article.get("date")]
    payload = {
        "site": "Rarissima",
        "subtitle": "Rare, cryptic, rediscovered, and newly described insect research",
        "updated": raw.get("updated") or now,
        "article_count": len(selected),
        "rare_count": sum(1 for article in selected if article.get("rare")),
        "feeds": raw.get("feeds") or [],
        "articles": selected,
    }
    write_ledger(payload)
    print(f"Polished {len(previous) if isinstance(previous, list) else 0} → {len(selected)} articles ({payload['rare_count']} rare)")
    if dated:
        print(f"Span {min(dated)[:10]} → {max(dated)[:10]}")
    return 0


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    feed_status: list[dict] = []
    collected: list[dict] = []
    seen_links: set[str] = set()

    for feed in FEEDS:
        print(f"Fetching {feed['name']} …", flush=True)
        raw, err = fetch_url(feed["url"])
        if err or not raw:
            feed_status.append({"id": feed["id"], "name": feed["name"], "ok": False, "error": err or "empty"})
            print(f"  FAIL: {err}")
            continue
        # Reject HTML landings
        head = raw[:200].lstrip().lower()
        if head.startswith(b"<!doctype") or head.startswith(b"<html"):
            feed_status.append(
                {"id": feed["id"], "name": feed["name"], "ok": False, "error": "HTML response, not RSS"}
            )
            print("  FAIL: HTML not RSS")
            continue
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            feed_status.append({"id": feed["id"], "name": feed["name"], "ok": False, "error": str(exc)})
            print(f"  FAIL parse: {exc}")
            continue

        parsed = parse_rss_items(root)
        count = 0
        for it in parsed:
            title = it["title"].strip()
            link = it["link"].strip()
            if not title or not link:
                continue
            if link in seen_links:
                continue
            summary = truncate(it["summary"], 320)
            date_iso = parse_date(it.get("date_raw") or "")
            score, is_rare, is_ento = score_item(title, summary, feed["id"], feed["trust"])
            if not is_ento and not is_rare:
                continue
            species = detect_species(f"{title} {summary}")
            article = {
                "id": article_id(link, title),
                "title": title,
                "link": link,
                "summary": summary,
                "source": feed["name"],
                "source_id": feed["id"],
                "date": date_iso,
                "score": score,
                "rare": is_rare,
                "species": species,
            }
            collected.append(article)
            seen_links.add(link)
            count += 1
        feed_status.append({"id": feed["id"], "name": feed["name"], "ok": True, "items": count})
        print(f"  OK: {count} kept from feed")
        time.sleep(0.25)

    # PubMed enrichment
    print("Fetching PubMed eutils …", flush=True)
    pm_items, pm_err = fetch_pubmed_items(25)
    if pm_err:
        feed_status.append({"id": "pubmed", "name": "PubMed", "ok": False, "error": pm_err})
        print(f"  FAIL: {pm_err}")
    else:
        kept = 0
        for it in pm_items:
            link = it["link"]
            if link in seen_links:
                continue
            title = it["title"]
            summary = it["summary"]
            score, is_rare, is_ento = score_item(title, summary, "pubmed", "high")
            # PubMed query already rare-filtered
            is_rare = True
            is_ento = True
            score = max(score, 50)
            species = detect_species(title)
            collected.append(
                {
                    "id": article_id(link, title),
                    "title": title,
                    "link": link,
                    "summary": summary,
                    "source": it["source"],
                    "source_id": "pubmed",
                    "date": it.get("date"),
                    "score": score,
                    "rare": is_rare,
                    "species": species,
                }
            )
            seen_links.add(link)
            kept += 1
        feed_status.append({"id": "pubmed", "name": "PubMed", "ok": True, "items": kept})
        print(f"  OK: {kept} PubMed items")

    print("Fetching Europe PMC archive …", flush=True)
    archive_items, archive_err = fetch_europepmc_archive()
    if archive_err and not archive_items:
        feed_status.append({"id": "europepmc", "name": "Europe PMC", "ok": False, "error": archive_err})
        print(f"  FAIL: {archive_err}")
    else:
        added = 0
        for article in archive_items:
            link = article["link"]
            if link in seen_links:
                continue
            collected.append(article)
            seen_links.add(link)
            added += 1
        status: dict = {"id": "europepmc", "name": "Europe PMC", "ok": True, "items": added}
        if archive_err:
            status["warning"] = archive_err
        feed_status.append(status)
        print(f"  OK: {added} archive items")

    previous = load_previous_articles()
    ok = sum(1 for feed in feed_status if feed.get("ok"))
    fail = sum(1 for feed in feed_status if not feed.get("ok"))
    print(f"Feeds OK: {ok}  Failed: {fail}")

    # Every source failed. Leave the last good ledger on disk.
    if not collected:
        if previous:
            print(f"No articles collected. Keeping last good {OUT} ({len(previous)} articles).")
            return 0
        now = datetime.now(timezone.utc).isoformat()
        write_ledger(
            {
                "site": "Rarissima",
                "subtitle": "Rare, cryptic, rediscovered, and newly described insect research",
                "updated": now,
                "article_count": 0,
                "rare_count": 0,
                "feeds": feed_status,
                "articles": [],
            }
        )
        print(f"No articles collected and no previous ledger. Wrote empty {OUT}.")
        return 0

    # cap_history re-checks every archived item, not only the ones just fetched.
    selected = cap_history(merge_articles(previous, collected))
    now = datetime.now(timezone.utc).isoformat()
    dated = [article["date"] for article in selected if article.get("date")]
    payload = {
        "site": "Rarissima",
        "subtitle": "Rare, cryptic, rediscovered, and newly described insect research",
        "updated": now,
        "article_count": len(selected),
        "rare_count": sum(1 for article in selected if article.get("rare")),
        "feeds": feed_status,
        "articles": selected,
    }
    write_ledger(payload)
    span = f"{min(dated)[:10]} → {max(dated)[:10]}" if dated else "undated"
    print(
        f"\nWrote {len(selected)} articles ({payload['rare_count']} rare-tagged, {span}) → {OUT}"
    )
    return 0


if __name__ == "__main__":
    if "--polish" in sys.argv:
        sys.exit(polish_only())
    sys.exit(main())
