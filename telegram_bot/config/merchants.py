from __future__ import annotations

# Maps a lowercased description spelling to the canonical display name used
# when grouping merchants in /summary. Lets us collapse rows for the same
# merchant typed with different spellings or transliterations.
MERCHANT_ALIASES: dict[str, str] = {
    "макдональдс": "McDonald's",
    "mcdonalds": "McDonald's",
    "mcdonald's": "McDonald's",
}


# A subscription may store only the plan in its description.
PLAN_DESCRIPTIONS: frozenset[str] = frozenset({"premium", "plus", "pro", "max", "max 20x"})


def canonical_merchant(description: str) -> str:
    stripped = description.strip()
    return MERCHANT_ALIASES.get(stripped.lower(), stripped)


def report_name(description: str, category: str, subcategory: str) -> str:
    """Name a row in reports and exports. Stored descriptions stay as typed."""
    name = canonical_merchant(description)
    if category == "subscriptions" and subcategory and name.lower() in PLAN_DESCRIPTIONS:
        return f"{subcategory} — {name}"
    return name
