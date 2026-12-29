import re

from ..preferences import Preferences

ISSUE_TYPES = {
    "bug": {"bug", "bug fix", "bugfix", "regression"},
    "feature": {"feature", "enhancement", "feature request"},
    "documentation": {"docs", "documentation"},
    "testing": {"test", "tests", "testing"},
    "performance": {"performance", "optimization"},
    "refactoring": {"refactor", "refactoring", "technical debt"},
}
EASY = {"good first issue", "easy", "beginner", "beginner friendly"}
HARD = {"hard", "advanced", "complex", "difficult"}
BLOCKED = {"blocked", "on hold", "needs discussion", "in progress", "claimed"}
DIFFICULTY_FIT = {
    "beginner": {"easy": 3, "medium": 1, "hard": -3},
    "intermediate": {"easy": 1, "medium": 3, "hard": -1},
    "advanced": {"medium": 2, "hard": 3},
}
SIZES = {"xs": "small", "s": "small", "m": "medium", "l": "large", "xl": "large"}


def rank_issues(issues: list[dict], profile: Preferences | None, limit: int) -> list[dict]:
    terms = {term.casefold() for term in profile.interests} if profile else set()
    if profile and profile.technology:
        terms.add(profile.technology.casefold())
    patterns = {term: re.compile(rf"(?<!\w){re.escape(term)}(?!\w)") for term in terms}
    experience = profile.experience if profile else "beginner"
    results = []

    for issue in issues:
        labels = [label["name"] for label in issue["labels"]]
        tags = {re.split(r"[:/]", label)[-1].strip().casefold() for label in labels}
        types = [name for name, aliases in ISSUE_TYPES.items() if tags & aliases]
        description = (issue["body"] or "")[:2000]
        text = " ".join([issue["title"], description, *labels]).casefold()
        matches = sorted(term for term, pattern in patterns.items() if pattern.search(text))
        scope = "unknown"
        for label in labels:
            size = re.fullmatch(r"size\s*[:/]\s*(xs|s|m|l|xl)", label.strip(), re.I)
            if size:
                scope = SIZES[size[1].lower()]
                break

        if tags & HARD:
            difficulty = "hard"
        elif tags & EASY:
            difficulty = "easy"
        elif "medium" in tags or "intermediate" in tags:
            difficulty = "medium"
        else:
            difficulty = "unknown"

        reasons = []
        if issue["assignees"]:
            availability = "assigned"
        elif issue["locked"] or tags & BLOCKED:
            availability = "needs confirmation"
        elif tags & {"help wanted", "good first issue"}:
            availability = "likely available"
        else:
            availability = "needs confirmation"

        if availability == "likely available":
            reasons.append("Unassigned and labeled for contributors")
        if difficulty != "unknown":
            reasons.append(f"Labels suggest {difficulty} difficulty")
        if matches:
            reasons.append("Matches " + ", ".join(matches))
        preferred = profile and profile.contribution in types
        if preferred:
            reasons.append(f"Matches preferred contribution type ({profile.contribution})")

        score = DIFFICULTY_FIT[experience].get(difficulty, 0) + min(3, len(matches))
        if preferred:
            score += 3
        if availability == "likely available":
            score += 2

        results.append({
            "number": issue["number"],
            "title": issue["title"],
            "url": issue["html_url"],
            "description": description,
            "labels": labels,
            "types": types,
            "difficulty": difficulty,
            "scope": scope,
            "availability": availability,
            "matched_skills": matches,
            "comments": issue["comments"],
            "updated_at": issue["updated_at"],
            "score": score,
            "reasons": reasons,
        })

    results.sort(key=lambda item: (item["availability"] != "assigned", item["score"], item["updated_at"]),
                 reverse=True)
    return results[:limit]
