# ADR-0049: JPEG scans and scanned PDFs

Status: accepted (owner: "Yes, build it", 2026-12-29). Run on the GB10 with the
real Qwen4 the same evening, on synthetic pages. Completes what ADR-0033 left open.

## Context

`analyze_document` read PNG scans and the text inside PDFs. A photo (JPEG) was refused, and a PDF made by a
scanner gave an empty answer without saying why. Nothing new may be downloaded, the gateway may not decode
untrusted pictures, and the model should not receive a stranger's file as it is.

## Decision

1. **A JPEG is rebuilt when stored** (`pel_core.media.jpeg`, no image library). Only the parts needed to decode
   it are kept. Place, device, colour profile, thumbnail, comments and anything after the end are dropped. The
   one fact kept from EXIF is which way up the picture is. Accepted: 8-bit baseline or progressive, grey or
   three colours, at most 50 million pixels and 64 scans. The file is not decoded in the gateway.
2. **The model sees only pictures drawn here.** A second confined step draws one page as a PNG, at most 1,600
   pixels on its longer side, with poppler's `pdftoppm` (the package that already provides `pdftotext`). A JPEG is
   placed in a one-page PDF and drawn the same way, upright. For each format exactly one program may run.
3. **A PDF keeps its own text.** Only pages without any are shown to the model, at most **10** per job, one at
   a time. Blank pages are recognised and skipped. The pages are joined in order, up to 20,000 characters.
4. **The result says what happened:** `model_read`, `model_read_pages` and `unread_pages`. Pages over the limit,
   pages the model failed on, and all of them when no vision model is configured, count as unread. If the
   model was tried on a PDF that has no text at all and read none of it, the job fails.
   An answer without a letter or a digit counts as unread, and `NO TEXT` as a page without words.
5. **The model answers in plain text, not in JSON.** ADR-0033 made it fill a JSON object. On its first real scanned
   PDF, Qwen4 then returned `:[` for a clean three-line page, every time, and the page counted as read. In plain
   text it read that page and seven others without a mistake (243 of 243 words). The text goes nowhere but the
   result, so a format protects nothing here. An answer that hits the 4,000-token limit is marked `truncated`.
6. **Labels as before.** Nothing above L2 is shown to a model: an L3 photo is refused and an L3 PDF gives counts.
7. **The heat guard covers it.** `analyze_document` ran in the CPU pool, which is not guarded, so a scan could
   load the GPU while the Spark was too hot. It now has its own guarded pool, `ocr`, separate from `vision` so
   that a live session or a video does not hold it up. `run_workflow` had the same gap (its steps call the
   models), so its pool is guarded too. A test names every job that runs unguarded.

## Consequences

- Reading a text PDF, or running a workflow without a model step, now also waits while the Spark is hot.
- A page with even one word of its own text is not shown to the model, so a scan with a typed footer keeps only
  the footer. The words around it are not reported as missing.
- **Search and graphs do not use this yet.** `index_document` still refuses a PDF without text and indexes only
  the text pages of a mixed one. Making model-read text citable needs its own decision, because an answer would
  then quote what a model believed it saw.
- `analyze_image` and video from an image still take PNG only.
- Migration 0038 allows `image/jpeg`. Going back deletes stored JPEG files' records.

## Not chosen

- *An image or OCR library* (Pillow, Tesseract): a new dependency, and the owner chose the vision model.
- *Sending the JPEG to the model as it is:* the model server would decode an untrusted file.
- *All pages of any length:* a 300-page scan would hold the GPU for a long time without anyone deciding so.
