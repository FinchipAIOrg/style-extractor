---
name: style-extractor
description: Use when an agent needs to describe the writing style of an article or the visual style/composition of an image, fully offline. Article mode computes CJK-aware structure/lexicon/rhythm/voice/device metrics and returns a style_card plus a reusable style_prompt. Image mode parses real PNG/JPEG/GIF header bytes (with a decoded palette for supported PNGs) and merges them with agent-supplied semantic observations. EXTRACTION ONLY — it never writes a similar article or generates an image. No network, no API keys.
---

# Style Extractor

## HARD BOUNDARY — READ THIS FIRST

**This Skill only EXTRACTS style. It never GENERATES content.**

- Article mode never rewrites, summarizes, or produces a new article "in the
  style of" the source. It returns measurements and a description.
- Image mode never renders, edits, or generates an image. It returns parsed
  file facts plus a description.
- `style_prompt` is a style-only instruction meant to be *handed to* some
  other generator later. It is built strictly from computed features /
  caller observations and never contains the source article's topic or
  content, and never names a living artist or a copyrighted character.

If the calling agent wants an actual article or image produced, that is a
different tool's job — not this one's.

A self-contained, offline, **zero-dependency** (Python standard library only)
FinChip Studio Skill with two modes:

1. **article** — deterministic style analysis of article text.
2. **image** — objective file-fact extraction from a real PNG/JPEG/GIF, merged
   with semantic observations supplied by the calling agent.

## Fixed Flow

Do not offer execution-mode choices. Build one JSON input object and call
`style_extractor.py`.

1. Pick the `mode`: `article` or `image`.
2. For `article`: put the text inline as `text`. Set `lang` only if you want
   to force `zh`/`en` instead of auto-detection.
3. For `image`: give a local `path` to a real PNG/JPEG/GIF file, and/or an
   `observations` object with whatever semantic fields you (the calling,
   presumably multimodal, agent) can actually judge by looking at the image.
   Provide at least one of `path`/`observations`.
4. Call the runner and read the single JSON object it prints on stdout.

## How to call style_extractor.py

Pass a JSON file path, or pipe the JSON object on stdin:

```bash
python3 style_extractor.py examples/article.json
```

```bash
echo '{"mode":"article","text":"..."}' | python3 style_extractor.py
```

### Mode: article

Input: `{mode: "article", text, lang?: "auto"|"zh"|"en"}`

The Skill segments the text into paragraphs/sentences (CJK-aware — Chinese
characters and Latin words are both counted as "units"), then computes:

- **structure** — paragraph/sentence counts, average and stddev sentence
  length, avg sentences per paragraph.
- **lexicon** — type/token ratio, Guiraud vocabulary richness, top content
  words, rare-word ratio (for zh: characters outside a bundled ~470-char
  common set; for en: words of 8+ characters).
- **rhythm** — punctuation profile/density, question/exclamation ratios,
  bullet/list usage, parenthetical count.
- **voice** — first/second/third-person marker counts and dominant person,
  tense hints (en only), imperative ratio, hedging vs. assertive markers and
  stance, emotive/sensory word density.
- **devices** — simile/metaphor markers, rhetorical questions, parallelism
  (shared sentence openings), direct address to the reader.
- **readability** — an in-house proxy index (`0.6 * avg_sentence_length + 40
  * rare_word_ratio`), explicitly not Flesch-Kincaid.

From these numbers it synthesizes:

- `style_card` — a natural-language paragraph describing the style, grounded
  in the computed numbers (matched to the detected/forced language).
- `style_prompt` — a compact, reusable style-only instruction built purely
  from the metrics. It never copies a word, phrase, or topic from the source.
- `evidence` — 2 to 4 short quotes (each ≤ 60 CJK chars / ≤ 120 Latin chars),
  each labelled with the trait it demonstrates (e.g. `longest_sentence`,
  `simile_or_metaphor`, `question`).

### Mode: image — division of labor

Image style has two kinds of information, and this Skill deliberately keeps
them separate:

- **Objective bytes-facts** (this script's job): `style_extractor.py` opens
  the real file at `path` and parses its actual bytes with the standard
  library — no guessing.
  - **PNG**: reads the `IHDR` chunk for width/height/bit-depth/color-type,
    and — for non-interlaced 8-bit PNGs with `IDAT`/optional `PLTE` — inflates
    the pixel stream with `zlib`, reverses the five PNG scanline filters by
    hand, samples up to 4096 pixels, and buckets them into a 5-color dominant
    palette plus brightness/saturation labels.
  - **JPEG**: walks the marker chain to the first `SOF` segment for
    width/height/precision. Pixel decoding (JPEG is DCT/Huffman-coded) is out
    of scope for a pure-stdlib parser, so `palette` is `null` by design.
  - **GIF**: reads the logical screen descriptor for width/height/version.
    `palette` is `null` by design for the same reason as JPEG.
  - Anything else (or a PNG/JPEG/GIF whose header can't be parsed) raises
    `UNSUPPORTED_FORMAT` — it is never guessed at.
- **Semantic observations** (the calling agent's job): things like
  `composition`, `subject`, `lighting`, `color_mood`, `medium`, `era`,
  `texture`, `camera` can only be judged by actually looking at the image.
  This script cannot see pixels as a human/multimodal model does, so it
  never invents these — it only merges whatever the caller supplies in
  `observations`. Fields the caller didn't supply are listed in `missing`.

Input: `{mode: "image", path?, observations?: {composition?, subject?,
lighting?, color_mood?, medium?, era?, texture?, camera?}, lang?}`.
Provide `path`, `observations`, or both — with neither there is nothing to
extract (`BAD_INPUT`).

Output: `facts` (source/path/byte_size/container/geometry/palette),
`observations` (the normalized, kept subset of what was supplied),
`style_card`, `style_prompt` (style/composition/colour only — no living
artist, no copyrighted character), `missing` (observation fields not
supplied), and `notes` (e.g. why a palette is `null`, or which unrecognised
observation keys were ignored).

## Success

On success the runner prints one JSON object and exits 0:

```text
result.ok == true
result.skill == "style-extractor"
result.mode == <the requested mode>
result.data is present
```

Machine-checkable per mode:

```text
article: data.style_card and data.style_prompt are non-empty strings;
         len(data.evidence) is between 2 and 4.
image:   data.facts.container.width/height match the real file's header
         when 'path' was given; data.facts.palette is null for JPEG/GIF.
```

Output is deterministic: running the same input twice produces byte-identical
stdout.

## Error handling

The whole program is wrapped so a Python traceback is never printed. On any
failure the Skill prints a structured envelope and exits `1`:

```json
{"ok": false, "skill": "style-extractor", "version": "0.1.0", "error": {"code": "UNKNOWN_MODE", "message": "Unknown mode 'x'. Expected one of: article, image."}}
```

Error codes:

- `BAD_INPUT` — input is not valid JSON, `text` is missing/empty for
  `article`, or `image` mode got neither `path` nor `observations`.
- `UNKNOWN_MODE` — `mode` is not `article` or `image`.
- `UNSUPPORTED_FORMAT` — the file at `path` is not a parsable PNG/JPEG/GIF
  (or its header is truncated / dimensions are invalid).
- `INTERNAL` — any unexpected failure (still returned as a clean envelope).

Success is `ok:true` + exit `0`; every error is `ok:false` + exit `1`.
