import httpx

from ..config import GITHUB_API_URL


async def search_repositories(language: str, technology: str | None, beginner: bool) -> list[dict]:
    terms = [f'language:"{language}"', "archived:false", "fork:false", "is:public"]
    if technology:
        terms.append(f'"{technology}" in:name,description,topics')
    if beginner:
        terms.append("good-first-issues:>0")

    return await get_items("search/repositories", {"q": " ".join(terms), "per_page": 50})


async def list_issues(repository_id: int) -> list[dict]:
    items = await get_items(
        f"repositories/{repository_id}/issues",
        {"state": "open", "sort": "updated", "direction": "desc", "per_page": 100},
    )
    return [item for item in items if "pull_request" not in item and item["state"] == "open"]


async def github_get(path: str, params: dict | None = None) -> dict | list:
    async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "OpenTrail"}) as client:
        response = await client.get(f"{GITHUB_API_URL}/{path}", params=params)
        response.raise_for_status()
        return response.json()


async def get_items(path: str, params: dict) -> list[dict]:
    data = await github_get(path, params)
    if isinstance(data, dict):
        data = data.get("items")
    if not isinstance(data, list):
        raise ValueError("Unexpected GitHub response")
    return data
