from urllib.parse import urlparse

ALLOWED_HOSTS = {"watchhentai.net", "www.watchhentai.net"}


def parse_watchhentai_url(value: str) -> str:
    """Validate and normalize a WatchHentai URL."""
    value = value.strip()
    parsed = urlparse(value)

    if parsed.scheme not in {"http", "https"} or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError("Send a valid https://watchhentai.net/ URL.")

    if parsed.username or parsed.password:
        raise ValueError("Credentials are not allowed in URLs.")

    return parsed._replace(scheme="https", netloc="watchhentai.net", fragment="").geturl()


def is_series_index(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.path.rstrip("/") == "/series"
