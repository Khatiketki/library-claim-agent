"""Reading and writing a sweep folder. Layout:

sweeps/<id>/
  meta.json            sweep metadata (id, captured_at, device, duration_s, country, currency)
  frames/f_000123.jpg  every saved frame; frame_ref values point here
  frames.jsonl         one line per frame: {"frame", "t", "blur", "glare", "brightness"}
  events.jsonl         user statements and agent markers from the live session, with timestamps
  transcript.jsonl     what was said, both sides
  stages/<stage>.json  output of each pipeline stage (each stage can be re-run on its own)
  claim_packet.json    final packet
  report.html          human-readable report
"""
from __future__ import annotations

import json
from pathlib import Path


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def append_jsonl(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


class SweepDir:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.frames_dir = self.root / "frames"
        self.stages_dir = self.root / "stages"

    @property
    def meta(self) -> dict:
        return read_json(self.root / "meta.json", {})

    def frames(self) -> list[dict]:
        return read_jsonl(self.root / "frames.jsonl")

    def events(self) -> list[dict]:
        return read_jsonl(self.root / "events.jsonl")

    def frame_path(self, frame: str) -> Path:
        return self.frames_dir / frame

    def stage(self, name: str, default=None):
        return read_json(self.stages_dir / f"{name}.json", default)

    def save_stage(self, name: str, data) -> None:
        write_json(self.stages_dir / f"{name}.json", data)
