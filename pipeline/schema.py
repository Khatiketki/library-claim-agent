"""The claim packet contract. Field names match the brief exactly; extra fields are additions, never replacements.

Rule: an empty field means "unknown". Every default here is empty / None, never a plausible-looking guess.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Sweep(BaseModel):
    id: str = ""
    captured_at: str = ""
    device: str = ""
    duration_s: float = 0
    country: str = ""
    currency: str = ""
    # additions
    frame_count: int = 0
    keyframe_count: int = 0


class Room(BaseModel):
    length_m: Optional[float] = None
    width_m: Optional[float] = None
    height_m: Optional[float] = None
    floor_area_m2: Optional[float] = None
    wall_area_m2: Optional[float] = None
    shelved_wall_area_m2: Optional[float] = None
    scale_method: str = ""
    confidence: float = 0
    # additions
    floor_area_ft2: Optional[float] = None
    wall_area_ft2: Optional[float] = None
    shelved_wall_area_ft2: Optional[float] = None
    shape_note: str = ""
    walls: list[dict] = Field(default_factory=list)


class BookPrice(BaseModel):
    amount: Optional[float] = None
    source: str = ""
    url: str = ""
    retrieved_at: str = ""
    converted: bool = False
    # additions
    original_amount: Optional[float] = None
    original_currency: str = ""
    fx_rate: Optional[float] = None


class UsedValue(BaseModel):
    amount: Optional[float] = None
    source: str = ""
    url: str = ""
    retrieved_at: str = ""
    condition_assumed: str = ""
    # additions
    converted: bool = False
    sample_size: int = 0


BookStatus = Literal["identified", "unidentified", "needs_appraisal"]


class Book(BaseModel):
    id: str = ""
    shelf: str = ""
    position: int = 0
    frame_ref: str = ""
    status: BookStatus = "unidentified"
    title: str = ""
    author: str = ""
    edition: str = ""
    isbn: str = ""
    spine_height_cm: Optional[float] = None
    spine_thickness_cm: Optional[float] = None
    id_confidence: float = 0
    replacement_cost: BookPrice = Field(default_factory=BookPrice)
    used_value: UsedValue = Field(default_factory=UsedValue)
    # additions: the evidence behind the line
    spine_text: str = ""
    publisher: str = ""
    orientation: str = ""
    frames_seen: list[str] = Field(default_factory=list)
    scale_source: str = ""
    match_source: str = ""
    user_notes: list[str] = Field(default_factory=list)


class ItemPrice(BaseModel):
    low: Optional[float] = None
    high: Optional[float] = None
    source: str = ""
    url: str = ""
    retrieved_at: str = ""
    # additions
    converted: bool = False
    sample_size: int = 0


class Dimensions(BaseModel):
    w: Optional[float] = None
    h: Optional[float] = None
    d: Optional[float] = None


ItemStatus = Literal["priced", "range", "needs_appraisal", "unpriced"]


class Item(BaseModel):
    id: str = ""
    category: str = ""
    description: str = ""
    brand_model: str = ""
    frame_ref: str = ""
    dimensions_cm: Dimensions = Field(default_factory=Dimensions)
    status: ItemStatus = "unpriced"
    replacement_cost: ItemPrice = Field(default_factory=ItemPrice)
    confidence: float = 0
    # additions
    material: str = ""
    frames_seen: list[str] = Field(default_factory=list)
    user_notes: list[str] = Field(default_factory=list)


class Totals(BaseModel):
    book_count: int = 0
    books_identified: int = 0
    books_unidentified: int = 0
    shelf_run_m: float = 0
    books_replacement_cost: float = 0
    books_used_value: float = 0
    items_replacement_cost_low: float = 0
    items_replacement_cost_high: float = 0
    excluded_from_totals: int = 0
    # additions
    books_needs_appraisal: int = 0
    items_needs_appraisal: int = 0


class ReviewEntry(BaseModel):
    ref_id: str
    reason: str


class ClaimPacket(BaseModel):
    sweep: Sweep = Field(default_factory=Sweep)
    room: Room = Field(default_factory=Room)
    books: list[Book] = Field(default_factory=list)
    items: list[Item] = Field(default_factory=list)
    totals: Totals = Field(default_factory=Totals)
    review_queue: list[ReviewEntry] = Field(default_factory=list)
    # additions
    stage_metrics: dict = Field(default_factory=dict)
