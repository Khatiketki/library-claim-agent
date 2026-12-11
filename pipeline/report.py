"""Human-readable HTML report, rendered from the packet only (no extra computation, so it cannot disagree
with claim_packet.json). Frame links open the saved frames next to the report."""
from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .schema import ClaimPacket

_env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=select_autoescape())


def _money(v, cur):
    return "" if v is None else f"{v:,.2f} {cur}"


def _num(v, unit=""):
    return "—" if v is None else f"{v:g}{unit}"


_env.filters["money"] = _money
_env.filters["num"] = _num
_env.filters["href"] = lambda ref: (ref or "").split("@")[0]


def write_report(packet: ClaimPacket, path: Path) -> None:
    html = _env.get_template("report.html").render(p=packet, cur=packet.sweep.currency)
    path.write_text(html, encoding="utf-8")
