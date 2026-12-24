"""Synthetic SAMPLE documents for the seeded workers: passport, offer letter, qualifications, photo.

Everything here is fictional and clearly marked:
- every PDF page carries a large "SAMPLE / SYNTHETIC" watermark and the footer
  "SAMPLE - SYNTHETIC DOCUMENT - NOT VALID FOR ANY PURPOSE";
- every photo is a drawn silhouette with "SAMPLE" written across it (no real face);
- nationality "UTO" is the ICAO specimen code, and passport numbers start with "SMP".
The passport has an MRZ with correct check digits (app/mrz.py), so the code checks have something
real to verify. It is drawn as a specimen data page (D52): photo placeholder box, labelled fields, the
two MRZ lines at the bottom (the very lines the check reads from the text layer), a big SPECIMEN /
SYNTHETIC watermark and issuing state UTO. The offer letter has a simple letterhead stamped SAMPLE.
Each "Label: value" stays on one text line so the code that reads the documents is unchanged. Files are built in memory with the standard library only (a minimal PDF writer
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


def pdf(lines: list[tuple], watermark: bool = True, footer: bool = True, graphics: list[str] | None = None,
        overlay: list[str] | None = None) -> bytes:
    """One A4 page. lines: (x, y, size, font, text) or (x, y, size, font, text, "r g b"); fonts "F1" Helvetica,
    "F2" Courier, "F3" Helvetica-Bold. Text is a real text layer, so it can be read back without OCR.
    graphics: raw PDF drawing operators painted first (boxes, bands); overlay: painted last (watermark)."""
    ops = list(graphics or [])
    if watermark and overlay is None:
        ops.append("q 0.85 g BT /F1 64 Tf 0.707 0.707 -0.707 0.707 130 260 Tm (SAMPLE / SYNTHETIC) Tj ET Q")
    for line in lines:
        x, y, size, font, text = line[:5]
        color = f"{line[5]} rg " if len(line) > 5 else ""
        ops.append(f"BT {color}/{font} {size} Tf {x} {y} Td ({_esc(text)}) Tj ET")
    ops.extend(overlay or [])
    if footer:                                   # off only in tests that need a page with no text at all
        ops.append(f"BT /F1 8 Tf 40 30 Td ({_esc(FOOTER)}) Tj ET")
    stream = "\n".join(ops).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R /F2 6 0 R /F3 7 0 R >> /ExtGState << /GS1 8 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        b"<< /Type /ExtGState /ca 0.22 /CA 0.22 >>",          # see-through ink for the watermark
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


# Drawing helpers (PDF operators). Colours are "r g b" in 0..1.
NAVY, INK, GREY, PAPER = "0.08 0.17 0.27", "0.08 0.11 0.16", "0.40 0.45 0.52", "0.93 0.96 0.95"


def _box(x: float, y: float, w: float, h: float, fill: str | None = None, stroke: str | None = "0.55 0.60 0.66") -> str:
    ops = []
    if fill:
        ops.append(f"{fill} rg {x} {y} {w} {h} re f")
    if stroke:
        ops.append(f"0.8 w {stroke} RG {x} {y} {w} {h} re S")
    return "q " + " ".join(ops) + " Q"


def _circle(cx: float, cy: float, r: float, fill: str) -> str:
    k = 0.5523 * r                                                   # Bezier approximation of a circle
    return (f"q {fill} rg {cx + r} {cy} m {cx + r} {cy + k} {cx + k} {cy + r} {cx} {cy + r} c "
            f"{cx - k} {cy + r} {cx - r} {cy + k} {cx - r} {cy} c {cx - r} {cy - k} {cx - k} {cy - r} {cx} {cy - r} c "
            f"{cx + k} {cy - r} {cx + r} {cy - k} {cx + r} {cy} c f Q")


def _labelled_line(x: float, y: float, label: str, value: str, size: int = 11) -> str:
    """'Label: value' on ONE text line (small grey label, bold value) so the code can still read it."""
    return (f"BT {GREY} rg /F1 7.5 Tf {x} {y} Td ({_esc(label)}:) Tj "
            f"{INK} rg /F3 {size} Tf ( {_esc(value)}) Tj ET")


def _watermark(words: list[tuple[str, int, float, float]]) -> list[str]:
    return [f"q /GS1 gs 0.75 0.10 0.10 rg BT /F3 {size} Tf 0.866 0.5 -0.5 0.866 {x} {y} Tm ({_esc(t)}) Tj ET Q"
            for t, size, x, y in words]


def passport(worker: dict[str, Any], *, document_number: str | None = None, mrz_lines: list[str] | None = None) -> bytes:
    """A specimen passport data page. Obviously fake: SPECIMEN watermark, UTO, drawn placeholder photo."""
    surname, given = _split(worker["full_name"])
    number = document_number or worker["passport_number"]
    lines = mrz_lines or mrz.build_td3(surname, given, number, worker["nationality"],
                                       worker["date_of_birth"], "X", worker["passport_expiry"])
    top, left, width, height = 800, 40, 515, 400
    g = [_box(left, top - height, width, height, fill=PAPER),                         # the data page
         _box(left, top - 44, width, 44, fill=NAVY, stroke=None),                     # header band
         _box(left + 12, top - height + 12, width - 24, 74, fill="1 1 1"),            # machine-readable zone
         _box(60, 520, 130, 170, fill="0.86 0.89 0.93"),                              # photo placeholder
         _circle(125, 630, 30, "0.66 0.71 0.78"),
         f"q 0.66 0.71 0.78 rg 75 530 m 78 575 95 595 125 597 c 155 595 172 575 175 530 c f Q"]
    t = [(left + 14, top - 28, 15, "F3", "UTOPIA (SPECIMEN STATE)  -  PASSPORT / PASSEPORT", "1 1 1"),
         (left + 440, top - 28, 15, "F3", "UTO", "1 1 1"),
         (left + 14, top - 60, 8, "F1", "SAMPLE / SYNTHETIC - fictional data for a software demo", GREY),
         (82, 538, 9, "F3", "PHOTO - SAMPLE", "0.70 0.12 0.12")]
    fields = [("Type", "P"), ("Issuing state", "UTO (specimen)"), ("Passport No", number),
              ("Surname", surname.upper()), ("Given names", given.upper()), ("Nationality", worker["nationality"]),
              ("Date of birth", worker["date_of_birth"]), ("Sex", "X"), ("Date of expiry", worker["passport_expiry"]),
              ("Authority", "Specimen Passport Office (fictional)")]
    fy = 690
    for label, value in fields:
        g.append(_labelled_line(215, fy, label, value))
        fy -= 18
    for n, line in enumerate(lines):                                                  # the MRZ the check reads
        t.append((58, 462 - 26 * n, 14, "F2", line, INK))
    t += [(40, 372, 9, "F1", "What this is: a SPECIMEN passport page generated by software for a demo. It is not a document of any country.", GREY),
          (40, 360, 9, "F1", "Issuing state UTO is the ICAO code reserved for specimens. The two lines at the bottom of the page are the", GREY),
          (40, 348, 9, "F1", "machine-readable zone (MRZ): the agent checks its check digits, the expiry date and the name against it.", GREY)]
    overlay = _watermark([("SPECIMEN", 92, 120, 470), ("SAMPLE / SYNTHETIC", 40, 150, 120)])
    return pdf(t, graphics=g, overlay=overlay)


def offer_letter(worker: dict[str, Any], employer: dict[str, Any], *, name: str | None = None,
                 extra: list[str] | None = None) -> bytes:
    """A one-page offer letter on a simple letterhead stamped SAMPLE. The labelled lines are what the code reads."""
    g = [_box(0, 772, 595, 70, fill=NAVY, stroke=None),                                # letterhead band
         _box(452, 790, 110, 36, fill="1 1 1", stroke="0.75 0.10 0.10"),               # SAMPLE stamp
         f"q 0.8 w 0.55 0.60 0.66 RG 40 210 m 240 210 l S Q"]                           # signature line
    t = [(40, 810, 20, "F3", employer["company"], "1 1 1"),
         (40, 790, 9, "F1", "1 Example Street, Sample City (fictional address)  -  hr@example.test", "0.85 0.89 0.94"),
         (468, 803, 16, "F3", "SAMPLE", "0.75 0.10 0.10"),
         (40, 740, 18, "F3", "OFFER OF EMPLOYMENT (SAMPLE)", INK),
         (40, 722, 8, "F1", "SAMPLE / SYNTHETIC - fictional data for a software demo", GREY),
         (40, 690, 10, "F1", "Dear candidate,", INK),
         (40, 672, 10, "F1", "We are pleased to offer you the position below. This letter is a SAMPLE made for a software demo.", INK)]
    g_fields = [("Employer", employer["company"]), ("Employee name", name or worker["full_name"]),
                ("Date of birth", worker["date_of_birth"]), ("Position", worker["occupation"]),
                ("Monthly salary", "0000 (sample value)")]
    y = 630
    for label, value in g_fields:
        g.append(_labelled_line(40, y, label, value))
        y -= 22
    y -= 6
    for text in extra or []:                                                           # tests: extra body lines
        t.append((40, y, 10, "F1", text, INK))
        y -= 18
    t += [(40, 216, 10, "F1", "Signed: Test HR Manager (fictional)", INK),
          (40, 196, 8, "F1", "Signature placeholder - no real signature", GREY)]
    overlay = _watermark([("SAMPLE", 110, 150, 330)])
    return pdf(t, graphics=g, overlay=overlay)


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
