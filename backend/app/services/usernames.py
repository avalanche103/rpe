def normalize_username(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = value.strip().lstrip("@").lower()
    return cleaned or None
