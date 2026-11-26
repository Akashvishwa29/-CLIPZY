"""Local MP4 retention and deterministic YouTube metadata drafts."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from .youtube_auth import StudioError

Language = Literal["en", "hi", "hinglish"]
CATEGORIES = {"20": "Gaming", "22": "People & Blogs", "24": "Entertainment", "1": "Film & Animation",
              "17": "Sports", "27": "Education", "28": "Science & Technology"}

_TEMPLATES = {
    "en": (
        "Video highlight", "Two videos compared",
        "A {duration:g}-second highlight selected from the source video.",
        "A {duration:g}-second comparison of two selected source segments.",
        "Source labels", "Comparison theme", "Spoken excerpt", "Vertical video",
    ),
    "hi": (
        "वीडियो की झलक", "दो वीडियो की तुलना",
        "मूल वीडियो से चुनी गई {duration:g} सेकंड की झलक।",
        "दो चुने गए वीडियो अंशों की {duration:g} सेकंड की तुलना।",
        "स्रोत के नाम", "तुलना का विषय", "बोला गया अंश", "वर्टिकल वीडियो",
    ),
    "hinglish": (
        "Video ki ek jhalak", "Do videos ka comparison",
        "Source video se chuna gaya {duration:g} second ka highlight.",
        "Do chune hue video segments ka {duration:g} second ka comparison.",
        "Source ke labels", "Comparison ka theme", "Boli gayi line", "Vertical format",
    ),
}

# The inferred event is a theme. Clipzy does not claim that the detector proved it.
_THEMES = {
    "vehicle_physics": ("Vehicle movement", "वाहनों की चाल", "Gaadiyon ki movement"),
    "police_behaviour": ("Police behavior", "पुलिस का व्यवहार", "Police ka behaviour"),
    "combat": ("Combat", "मुकाबला", "Combat"),
    "vehicle_damage": ("Vehicle damage", "वाहन का नुकसान", "Gaadi ka damage"),
    "destruction": ("Destruction", "तोड़फोड़", "Tod-phod"),
    "explosions": ("Explosions", "विस्फोट", "Dhamake"),
    "water_physics": ("Water effects", "पानी के प्रभाव", "Paani ke effects"),
    "weather_and_lighting": ("Weather and lighting", "मौसम और रोशनी", "Mausam aur roshni"),
    "environment": ("Environment", "परिवेश", "Aas-paas ka environment"),
    "character_animations": ("Character animation", "किरदारों की ऐनिमेशन", "Characters ki animation"),
    "npc_behaviour": ("NPC behavior", "एनपीसी का व्यवहार", "NPC ka behaviour"),
    "graphics_and_realism": ("Visual detail", "दृश्य की बारीकियाँ", "Visual details"),
    "small_gameplay_details": ("Gameplay details", "गेमप्ले की बारीकियाँ", "Gameplay details"),
}


def _clean(value, length):
    return " ".join(str(value or "").replace("<", "").replace(">", "").split())[:length]


def make_context(clip, labels=None, *, comparison=False):
    context = {"comparison": comparison, "theme": clip.get("category", ""), "excerpt": ""}
    if comparison:
        context["labels"] = [_clean(label, 44) for label in (labels or ())]
    elif clip.get("edl_path"):
        try:
            edl = json.loads(Path(clip["edl_path"]).read_text())
            cues = edl.get("caption_timings", [])
            context["excerpt"] = next((_clean(cue.get("text"), 96) for cue in cues if cue.get("text")), "")
        except (OSError, ValueError):
            pass
    return context


def local_metadata(context, duration, language: Language):
    highlight, compare, highlight_desc, compare_desc, labels, theme, spoken, alternative = _TEMPLATES[language]
    is_compare = context["comparison"]
    title = compare if is_compare else highlight
    description = (compare_desc if is_compare else highlight_desc).format(duration=duration)
    category, hashtags, tags = "22", ["#VideoHighlight"], ["video highlight"]
    alternatives = [f"{title} | {alternative}"]
    if is_compare:
        category, hashtags, tags = "20", ["#Gameplay", "#GameplayComparison"], ["gameplay comparison"]
        source_labels = [label for label in context.get("labels", []) if label]
        if source_labels:
            description += f"\n{labels} — {' / '.join(source_labels)}."
        detected = _THEMES.get(context.get("theme"))
        if detected:
            label = detected[tuple(_TEMPLATES).index(language)]
            title = f"{title} | {label}"
            description += f"\n{theme} — {label}."
            tags.append(detected[0])
    elif context.get("excerpt"):
        description += f'\n{spoken} — “{context["excerpt"]}”'
        alternatives.append(highlight)
        title = f'“{context["excerpt"][:70].rstrip()}” | {highlight}'[:100]
    return {"title": title, "description": description, "hashtags": hashtags, "tags": tags,
            "category": category, "alternatives": alternatives, "language": language}


class ReviewMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(max_length=5000)
    hashtags: list[str] = Field(max_length=60)
    tags: list[str] = Field(max_length=100)
    category: str
    language: Language

    @model_validator(mode="after")
    def check_youtube_limits(self):
        if self.category not in CATEGORIES:
            raise ValueError("Select a video category.")
        if re.search(r"[<>\x00-\x08\x0b\x0c\x0e-\x1f]", self.title + self.description):
            raise ValueError("Title and description cannot contain angle brackets or control characters.")
        if any(not re.fullmatch(r"#[\w\u0900-\u097f]+", item) for item in self.hashtags):
            raise ValueError("Enter space-separated hashtags that begin with #.")
        if any(not tag or len(tag) > 500 or re.search(r"[,<>\x00-\x1f]", tag) for tag in self.tags):
            raise ValueError("Enter non-empty comma-separated search tags without angle brackets.")
        tag_length = len(",".join(f'"{tag}"' if " " in tag else tag for tag in self.tags))
        if tag_length > 500:
            raise ValueError("Search tags exceed YouTube's 500-character limit including separators.")
        if len(self.full_description().encode("utf-8")) > 5000:
            raise ValueError("The description and hashtags together must fit within 5,000 UTF-8 bytes.")
        return self

    def full_description(self):
        return "\n\n".join(filter(None, (self.description, " ".join(self.hashtags))))


class PublishReview(ReviewMetadata):
    channel_id: str = Field(min_length=1, max_length=128)
    visibility: Literal["private", "unlisted", "public"] = "private"
    audience: StrictBool
    disclosure: StrictBool
    confirmed: StrictBool

    @model_validator(mode="after")
    def require_confirmation(self):
        if not self.confirmed:
            raise ValueError("Confirm that you reviewed the video, metadata, audience and publishing permissions.")
        return self

    def resource(self):
        return {
            "snippet": {"title": self.title, "description": self.full_description(), "tags": self.tags,
                        "categoryId": self.category},
            "status": {"privacyStatus": self.visibility, "selfDeclaredMadeForKids": self.audience,
                       "containsSyntheticMedia": self.disclosure},
        }


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class StudioLibrary:
    def __init__(self, root):
        self.root = root

    @contextmanager
    def database(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        connection = sqlite3.connect(self.root / "studio.sqlite3", timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                connection.execute("""CREATE TABLE IF NOT EXISTS clips (
                    id TEXT PRIMARY KEY, digest TEXT NOT NULL, context TEXT NOT NULL, draft TEXT NOT NULL
                )""")
                yield connection
        finally:
            connection.close()

    def path(self, clip_id):
        if not re.fullmatch(r"[0-9a-f]{32}", clip_id):
            raise StudioError("The retained MP4 was not found.", "not_found", 404)
        return self.root / f"{clip_id}.mp4"

    def retain(self, path, info, context, language: Language):
        # Copy in chunks so a new generation or Clear Clips cannot remove a pending review.
        clip_id = uuid.uuid4().hex
        target = self.path(clip_id)
        draft = {
            "id": clip_id, "filename": path.name, "duration": info["duration"],
            "resolution": info["resolution"], "kind": "Compare" if context["comparison"] else "Create Clips",
            "metadata": local_metadata(context, info["duration"], language),
        }
        try:
            with self.database() as db:
                digest = hashlib.sha256()
                with path.open("rb") as source, target.open("xb") as saved:
                    while chunk := source.read(1024 * 1024):
                        digest.update(chunk)
                        saved.write(chunk)
                draft["bytes"] = target.stat().st_size
                db.execute("INSERT INTO clips VALUES (?, ?, ?, ?)", (
                    clip_id, digest.hexdigest(), json.dumps(context), json.dumps(draft),
                ))
        except (OSError, sqlite3.Error):
            target.unlink(missing_ok=True)
            raise
        return clip_id

    def list(self):
        with self.database() as db:
            return [json.loads(row["draft"]) for row in db.execute("SELECT draft FROM clips ORDER BY rowid DESC")]

    def get(self, clip_id):
        path = self.path(clip_id)
        with self.database() as db:
            row = db.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
        if row is None or not path.is_file():
            raise StudioError("The retained MP4 was not found.", "not_found", 404)
        return json.loads(row["draft"]), json.loads(row["context"]), row["digest"]

    def remove(self, clip_id):
        path = self.path(clip_id)
        with self.database() as db:
            db.execute("DELETE FROM clips WHERE id = ?", (clip_id,))
        path.unlink(missing_ok=True)

    def save(self, clip_id, metadata):
        with self.database() as db:
            row = db.execute("SELECT draft FROM clips WHERE id = ?", (clip_id,)).fetchone()
            if row is None:
                raise StudioError("The retained MP4 was not found.", "not_found", 404)
            draft = json.loads(row["draft"])
            draft["metadata"] = metadata
            db.execute("UPDATE clips SET draft = ? WHERE id = ?", (json.dumps(draft), clip_id))
        return draft
