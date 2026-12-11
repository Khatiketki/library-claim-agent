"""All runtime settings come from the environment (.env). Nothing about the test room is hardcoded."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
SWEEPS_DIR = ROOT / "sweeps"

# Physical size of supported reference objects, in cm (width, height of the long edge orientation-free).
REFERENCE_OBJECTS_CM = {
    "letter": (21.59, 27.94),  # US Letter sheet
    "a4": (21.0, 29.7),
    "card": (5.398, 8.56),  # ISO/IEC 7810 ID-1 (credit card size)
}


@dataclass
class Settings:
    google_api_key: str = field(default_factory=lambda: os.getenv("GOOGLE_API_KEY") or os.getenv("GOOGLE_API_KEY_FREE", ""))
    # Same defaults as the reference app (insurance_claim_live_agent_team)
    live_model: str = field(default_factory=lambda: os.getenv("LIVE_MODEL", "gemini-3.8-live"))
    # 3.6 Flash: measured ~11 s per shelf frame with every test spine read correctly; 3.8 Flash was returning
    # 503 "high demand" at the time. The fallback is used automatically on 503/429.
    vision_model: str = field(default_factory=lambda: os.getenv("VISION_MODEL", "gemini-3.6-flash"))
    vision_model_fallback: str = field(default_factory=lambda: os.getenv("VISION_MODEL_FALLBACK", "gemini-3.5-flash"))
    # frames read in parallel. A dense shelf frame takes 30-45 s to read, so time-to-packet is set by how many
    # run at once, not by the model. 12 stays well inside paid Tier 1 rate limits.
    vision_concurrency: int = field(default_factory=lambda: int(os.getenv("VISION_CONCURRENCY", "12")))
    country: str = field(default_factory=lambda: os.getenv("COUNTRY", "US"))
    currency: str = field(default_factory=lambda: os.getenv("CURRENCY", "USD"))
    ebay_client_id: str = field(default_factory=lambda: os.getenv("EBAY_CLIENT_ID", ""))
    ebay_client_secret: str = field(default_factory=lambda: os.getenv("EBAY_CLIENT_SECRET", ""))
    serpapi_key: str = field(default_factory=lambda: os.getenv("SERPAPI_KEY", ""))
    google_books_api_key: str = field(default_factory=lambda: os.getenv("GOOGLE_BOOKS_API_KEY", ""))
    appraisal_threshold: float = field(default_factory=lambda: float(os.getenv("APPRAISAL_THRESHOLD", "150")))
    reference_object: str = field(default_factory=lambda: os.getenv("REFERENCE_OBJECT", "letter"))


def settings() -> Settings:
    return Settings()
