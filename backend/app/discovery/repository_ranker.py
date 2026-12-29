import re
from datetime import datetime, timezone
from ..preferences import Preferences


def rank_repositories(candidates: list[dict], preferences: Preferences) -> list[dict]:
    today = datetime.now(timezone.utc).date()
    results = []
    interests = {
        term.casefold(): re.compile(rf"(?<!\w){re.escape(term.casefold())}(?!\w)")
        for term in preferences.interests
    }
    weights = {"technology": 25, "interests": 20, "opportunities": 20,
               "activity": 15, "friendliness": 10, "complexity": 10}

    for repo in candidates:
        license_id = (repo.get("license") or {}).get("spdx_id")
        if not license_id or license_id in {"NOASSERTION", "NONE"}:
            continue
        if repo["archived"] or repo["fork"] or repo["disabled"]:
            continue
        if not repo["has_issues"] or not repo["pushed_at"]:
            continue
        if (repo["language"] or "").casefold() != preferences.language.casefold():
            continue

        description = repo["description"] or ""
        keywords = " ".join([repo["full_name"], description, *repo["topics"]]).casefold()
        matches = sorted(term for term, pattern in interests.items() if pattern.search(keywords))
        days = max(0, (today - datetime.fromisoformat(repo["pushed_at"]).date()).days)
        size_kb = repo["size"]
        size = "medium"
        if size_kb < 10_000:
            size = "small"
        elif size_kb >= 100_000:
            size = "large"

        # GitHub includes pull requests in open_issues_count.
        open_count = repo["open_issues_count"]
        beginner = preferences.experience == "beginner"
        scores = {
            "technology": weights["technology"],
            "activity": round(weights["activity"] * max(0, 180 - days) / 180),
            "opportunities": min(open_count, weights["opportunities"]),
            "friendliness": weights["friendliness"] if beginner else 0,
        }
        reasons = [
            repo["language"],
            f"Last push {days} days ago",
            f"{open_count} open issues and pull requests combined",
        ]
        if preferences.technology:
            reasons.append(f"Matched GitHub search for {preferences.technology}")
        if interests:
            scores["interests"] = round(weights["interests"] * len(matches) / len(interests))
            if matches:
                reasons.append("Matches " + ", ".join(matches))
        if beginner:
            reasons.append("GitHub reports open good first issues")
        elif "hacktoberfest" in repo["topics"]:
            scores["friendliness"] = weights["friendliness"]
            reasons.append("Tagged hacktoberfest")
        if preferences.complexity:
            scores["complexity"] = weights["complexity"] if size == preferences.complexity else 0
            reasons.append(f"{size.capitalize()} repository by disk size ({size_kb} KB)")

        possible = sum(weights[factor] for factor in scores)
        results.append({
            "id": repo["id"],
            "full_name": repo["full_name"],
            "size_kb": size_kb,
            "url": repo["html_url"],
            "description": description,
            "license": license_id,
            "score": round(100 * sum(scores.values()) / possible),
            "points": scores,
            "possible_points": possible,
            "reasons": reasons,
        })

    results.sort(key=lambda item: item["score"], reverse=True)
    return results[:preferences.limit]
