"""Synthetic SAMPLE documents for the seeded workers: passport, offer letter, qualifications, photo.

Everything here is fictional and clearly marked:
- every PDF page carries a large "SAMPLE / SYNTHETIC" watermark and the footer
  "SAMPLE - SYNTHETIC DOCUMENT - NOT VALID FOR ANY PURPOSE";
- every photo is a drawn silhouette with "SAMPLE" written across it (no real face);
- nationality "UTO" is the ICAO specimen code, and passport numbers start with "SMP".
The passport has an MRZ with correct check digits (app/mrz.py), so the code checks have something
real to verify. Files are built in memory with the standard library only (a minimal PDF writer
with a real text layer, and a PNG writer), so no image library is needed.

document_set(worker) returns the files the employer "sends" for that worker. The variations
used by the demo and tests come from data/seed/workers.json:
  documents_provided  which checklist items are included (a missing one is simply absent)
  offer_letter_name   a different name on the offer letter (name mismatch across documents)
  expiry_in_days      an expired or soon-to-expire passport (set at seed time)
"""
from __future__ import annotations

import json
import struct
import zlib
from datetime import date
from typing import Any

from . import config, mrz

FOOTER = "SAMPLE - SYNTHETIC DOCUMENT - NOT VALID FOR ANY PURPOSE"


# ---------------------------------------------------------------- Minimal PDF writer
def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf(lines: list[tuple[float, float, int, str, str]], watermark: bool = True, footer: bool = True) -> bytes:
    """One A4 page. lines: (x, y, size, font "F1" Helvetica | "F2" Courier, text). Text is a real text
    layer, so it can be read back without OCR."""
    ops = []
    if watermark:
        ops.append("q 0.85 g BT /F1 64 Tf 0.707 0.707 -0.707 0.707 130 260 Tm (SAMPLE / SYNTHETIC) Tj ET Q")
    for x, y, size, font, text in lines:
        ops.append(f"BT /{font} {size} Tf {x} {y} Td ({_esc(text)}) Tj ET")
    if footer:                                   # off only in tests that need a page with no text at all
        ops.append(f"BT /F1 8 Tf 40 30 Td ({_esc(FOOTER)}) Tj ET")
    stream = "\n".join(ops).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n%SAMPLE\n"), []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Title (SAMPLE) >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _page(title: str, body: list[str], mrz_lines: list[str] | None = None) -> bytes:
    lines = [(40, 780, 18, "F1", title), (40, 758, 9, "F1", "SAMPLE / SYNTHETIC - fictional data for a software demo")]
    y = 720
    for text in body:
        lines.append((40, y, 11, "F1", text))
        y -= 20
    for n, line in enumerate(mrz_lines or []):
        lines.append((40, 120 - 16 * n, 11, "F2", line))
    return pdf(lines)


# ---------------------------------------------------------------- Minimal PNG writer
_FONT = {  # 5x7 bitmap glyphs, enough to write "SAMPLE" on the placeholder photo
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
}


def png(width: int, height: int, label: str = "SAMPLE") -> bytes:
    """A grey placeholder 'photo': head-and-shoulders silhouette with the label written across it."""
    bg, fg, ink = (226, 232, 240), (148, 163, 184), (180, 30, 30)
    px = [[bg] * width for _ in range(height)]
    cx, cy, r = width // 2, int(height * 0.38), max(2, width // 5)
    for y in range(height):
        for x in range(width):
            if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                px[y][x] = fg
            elif y > cy + r and abs(x - cx) <= (y - cy) * 0.9 and y < height:
                px[y][x] = fg
    scale = max(1, width // (len(label) * 6 + 2))
    x0, y0 = (width - len(label) * 6 * scale) // 2, int(height * 0.8)
    for i, ch in enumerate(label):
        for gy, row in enumerate(_FONT.get(ch, [])):
            for gx, bit in enumerate(row):
                if bit == "1":
                    for dy in range(scale):
                        for dx in range(scale):
                            yy, xx = y0 + gy * scale + dy, x0 + (i * 6 + gx) * scale + dx
                            if 0 <= yy < height and 0 <= xx < width:
                                px[yy][xx] = ink
    raw = b"".join(b"\x00" + bytes(c for p in row for c in p) for row in px)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"tEXt", b"Comment\x00SAMPLE / SYNTHETIC placeholder photo, not a real person")
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- The four checklist documents
def _split(full_name: str) -> tuple[str, str]:
    given, _, surname = full_name.partition(" ")
    return surname or given, given if surname else ""


def passport(worker: dict[str, Any], *, document_number: str | None = None, mrz_lines: list[str] | None = None) -> bytes:
    surname, given = _split(worker["full_name"])
    lines = mrz_lines or mrz.build_td3(surname, given, document_number or worker["passport_number"], worker["nationality"],
                                       worker["date_of_birth"], "X", worker["passport_expiry"])
    return _page("PASSPORT (SAMPLE)", [
        "Type: P    Issuing state: UTO (specimen)",
        f"Surname: {surname.upper()}",
        f"Given names: {given.upper()}",
        f"Passport No: {document_number or worker['passport_number']}",
        f"Nationality: {worker['nationality']}",
        f"Date of birth: {worker['date_of_birth']}",
        f"Date of expiry: {worker['passport_expiry']}",
    ], lines)


def offer_letter(worker: dict[str, Any], employer: dict[str, Any], *, name: str | None = None,
                 extra: list[str] | None = None) -> bytes:
    return _page("OFFER OF EMPLOYMENT (SAMPLE)", [
        f"Employer: {employer['company']}",
        f"Employee name: {name or worker['full_name']}",
        f"Date of birth: {worker['date_of_birth']}",
        f"Position: {worker['occupation']}",
        "Monthly salary: 0000 (sample value)",
        "Signed: Test HR Manager (fictional)",
        *(extra or []),
    ])


def qualifications(worker: dict[str, Any], *, name: str | None = None) -> bytes:
    return _page("CERTIFICATE OF QUALIFICATION (SAMPLE)", [
        f"Awarded to: {name or worker['full_name']}",
        f"Date of birth: {worker['date_of_birth']}",
        f"Qualification: Diploma in {worker['occupation']}",
        "Issued by: Sample Institute of Technology (fictional)",
    ])


def photo(width: int = 300, height: int = 400) -> bytes:
    return png(width, height)


def _seed_variations() -> dict[str, dict[str, Any]]:
    data = json.loads((config.SEED_DIR / "workers.json").read_text(encoding="utf-8"))
    return {w["worker_id"]: w for w in data["workers"]}


def document_set(worker: dict[str, Any], employer: dict[str, Any]) -> list[tuple[str, str, bytes, str]]:
    """(doc_type, filename, bytes, mime) for each document the employer sends for this worker."""
    seed = _seed_variations().get(worker["id"], {})
    provided = seed.get("documents_provided", ["passport", "offer_letter", "qualifications", "photo"])
    wid = worker["id"]
    files = {
        "passport": (f"{wid}-passport-SAMPLE.pdf", lambda: passport(worker), "application/pdf"),
        "offer_letter": (f"{wid}-offer-letter-SAMPLE.pdf",
                         lambda: offer_letter(worker, employer, name=seed.get("offer_letter_name")), "application/pdf"),
        "qualifications": (f"{wid}-qualifications-SAMPLE.pdf", lambda: qualifications(worker), "application/pdf"),
        "photo": (f"{wid}-photo-SAMPLE.png", photo, "image/png"),
    }
    return [(t, files[t][0], files[t][1](), files[t][2]) for t in ("passport", "offer_letter", "qualifications", "photo")
            if t in provided]


__all__ = ["pdf", "png", "passport", "offer_letter", "qualifications", "photo", "document_set", "FOOTER", "date"]
