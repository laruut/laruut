import json
import os

PROFILE_FILE = os.path.join(os.path.dirname(__file__), "user_profile.json")


def profile_exists() -> bool:
    return os.path.exists(PROFILE_FILE)


def save_profile(data: dict) -> None:
    with open(PROFILE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_profile() -> dict:
    with open(PROFILE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)
