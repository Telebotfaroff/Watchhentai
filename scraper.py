import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from url_parser import parse_watchhentai_url

BASE_URL = "https://watchhentai.net/"
SERIES_INDEX = urljoin(BASE_URL, "series/")
ALLOWED_HOSTS = {"watchhentai.net", "www.watchhentai.net"}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; WatchHentaiBot/1.0)",
    "Accept": "text/html,application/xhtml+xml",
}
TIMEOUT = 25


def fetch_soup(url: str) -> BeautifulSoup:
    response = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


def _clean_title(anchor) -> str:
    image = anchor.find("img")
    title = anchor.get("title") or (image.get("alt") if image else None)
    return (title or anchor.get_text(" ", strip=True)).strip()


def scrape_series_page(page: int = 1) -> dict:
    if page < 1 or page > 500:
        raise ValueError("Page must be between 1 and 500.")

    url = SERIES_INDEX if page == 1 else urljoin(SERIES_INDEX, f"page/{page}/")
    soup = fetch_soup(url)
    results = []
    seen = set()

    for anchor in soup.select("a[href]"):
        href = urljoin(url, anchor.get("href", ""))
        parsed = urlparse(href)
        path = parsed.path.rstrip("/")
        if parsed.hostname not in ALLOWED_HOSTS:
            continue
        if not path.startswith("/series/") or path == "/series":
            continue
        if re.search(r"/(page|genre|year|letter)/", path):
            continue
        title = _clean_title(anchor)
        if not title or len(title) < 2 or href in seen:
            continue
        if anchor.find_parent(["nav", "header", "footer"]):
            continue
        seen.add(href)
        results.append({"title": title[:180], "url": href})

    page_text = soup.get_text(" ", strip=True)
    match = re.search(r"Page\s+\d+\s+of\s+(\d+)", page_text, re.I)
    total_pages = int(match.group(1)) if match else None
    return {"page": page, "total_pages": total_pages, "series": results[:60], "source_url": url}


def scrape_series_details(url: str) -> dict:
    """Extract the series title and unique episode URLs from an individual series page."""
    url = parse_watchhentai_url(url)
    if not urlparse(url).path.startswith("/series/"):
        raise ValueError("That URL is not an individual series page.")

    soup = fetch_soup(url)
    heading = soup.find("h1")
    title = heading.get_text(" ", strip=True) if heading else (
        soup.title.get_text(" ", strip=True) if soup.title else "Series"
    )
    episodes = []
    seen = set()

    for anchor in soup.select('a[href*="/videos/"]'):
        episode_url = urljoin(url, anchor.get("href", ""))
        parsed = urlparse(episode_url)
        if parsed.hostname not in ALLOWED_HOSTS or not parsed.path.startswith("/videos/"):
            continue
        episode_url = parse_watchhentai_url(episode_url)
        canonical = parsed.path.rstrip("/") + "/"
        if canonical in seen:
            continue
        label = _clean_title(anchor)
        if not label:
            label = parsed.path.rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
        seen.add(canonical)
        episodes.append({"title": label[:180], "url": episode_url})

    return {"title": title[:220], "url": url, "episodes": episodes}


def extract_download_url(episode_url: str) -> str:
    """Resolve the site's Download button to its direct media URL."""
    episode_url = parse_watchhentai_url(episode_url)
    episode_soup = fetch_soup(episode_url)
    download_link = episode_soup.select_one('a[href*="/download/"]')
    if not download_link:
        raise ValueError("The episode page has no Download link.")

    download_page_url = urljoin(episode_url, download_link.get("href", ""))
    download_soup = fetch_soup(download_page_url)
    button = download_soup.select_one("[data-download-url]")
    if not button:
        raise ValueError("The Download page did not expose a direct media URL.")

    media_url = (button.get("data-download-url") or "").strip()
    if not media_url:
        raise ValueError("The Download button contains an empty media URL.")
    media_url = urljoin(download_page_url, media_url)
    if urlparse(media_url).scheme not in {"http", "https"}:
        raise ValueError("The Download button returned an unsupported URL.")
    return media_url


def scrape_page_metadata(url: str) -> dict:
    url = parse_watchhentai_url(url)
    soup = fetch_soup(url)

    title = ""
    og_title = soup.find("meta", property="og:title")
    if og_title:
        title = (og_title.get("content") or "").strip()
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)
    if not title:
        heading = soup.find(["h1", "h2"])
        title = heading.get_text(" ", strip=True) if heading else "WatchHentai item"

    description = soup.find("meta", attrs={"name": "description"})
    image = soup.find("meta", property="og:image")
    return {
        "title": title[:250],
        "description": (description.get("content", "") if description else "")[:700],
        "thumbnail": image.get("content", "") if image else "",
        "url": url,
    }
