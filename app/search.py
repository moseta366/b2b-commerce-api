"""Web search provider (Tavily). Free tier, no card; the key goes in TAVILY_API_KEY."""
import httpx

from .config import settings

TAVILY_URL = "https://api.tavily.com/search"


class SearchError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def search_web(query: str, max_results: int = 10, exclude_domains=None, country: str | None = "india") -> list:
    """Returns [{"title", "url", "snippet"}, ...]."""
    if not settings.tavily_api_key:
        raise SearchError("Search provider is not configured", 503)
    payload = {"query": query, "max_results": max(1, min(max_results, 20)), "search_depth": "basic"}
    if exclude_domains:
        payload["exclude_domains"] = list(exclude_domains)[:150]
    if country:
        payload["country"] = country  # boosts pages from that country (full lowercase name)

    def _post(body):
        return httpx.post(
            TAVILY_URL, json=body, timeout=20,
            headers={"Authorization": f"Bearer {settings.tavily_api_key}"},
        )

    try:
        resp = _post(payload)
        if resp.status_code == 400 and "country" in payload:
            payload.pop("country")  # provider did not accept the country hint: search without it
            resp = _post(payload)
    except httpx.HTTPError:
        raise SearchError("Could not reach the search provider")
    if resp.status_code in (401, 403):
        raise SearchError("The search API key was rejected")
    if resp.status_code in (429, 432, 433):
        raise SearchError("Search quota reached for now, try again later", 429)
    if resp.status_code >= 400:
        raise SearchError(f"Search provider error ({resp.status_code})")
    return [
        {"title": x.get("title") or "", "url": x.get("url") or "", "snippet": x.get("content") or ""}
        for x in resp.json().get("results", [])
    ]
