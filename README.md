# Style Extractor Skill

A self-contained, offline, **zero-dependency** FinChip Studio Skill that
extracts a reusable description of *style* — never content — from either an
article or an image.

**Extraction only.** This Skill never writes a similar article and never
generates or renders an image. Given text, it returns measurements and a
style description. Given an image file, it parses the file's real bytes for
objective facts (dimensions, format, and — for supported PNGs — a decoded
dominant palette) and merges them with semantic observations supplied by the
calling (presumably multimodal) agent. It has two modes:

1. **article** — CJK-aware structure/lexicon/rhythm/voice/device metrics,
   synthesized into a `style_card` and a reusable `style_prompt`.
2. **image** — real PNG/JPEG/GIF header parsing (plus PNG pixel/palette
   decoding) merged with caller-supplied `observations`, synthesized into the
   same `style_card` / `style_prompt` shape.

## Install

No installation and no `pip` are needed — the Skill uses only the Python
standard library (`json`, `argparse`, `sys`, `re`, `struct`, `zlib`, `math`,
`collections`, `unicodedata`, `typing`).

Just confirm you have Python 3.9 or newer:

```bash
python3 --version   # expect Python 3.9+
```

Then clone the repo and run `style_extractor.py`. On EC2 (Amazon Linux) the
system `python3` is sufficient; there is nothing else to provision.

## Invocation

Pass a JSON file path, or pipe the JSON object on stdin:

```bash
python3 style_extractor.py examples/article.json
```

```bash
echo '{"mode":"article","text":"..."}' | python3 style_extractor.py
```

### Input shape

```jsonc
// article
{"mode": "article", "text": "...", "lang": "auto"}   // lang defaults to "auto"

// image — provide 'path', 'observations', or both
{
  "mode": "image",
  "path": "examples/sample_gradient.png",
  "observations": {
    "composition": "five horizontal color bands stacked edge to edge",
    "color_mood": "bold, saturated primaries"
  },
  "lang": "auto"
}
```

`observations` keys are all optional strings: `composition`, `subject`,
`lighting`, `color_mood`, `medium`, `era`, `texture`, `camera`.

## Success output example

Running `python3 style_extractor.py examples/image.json` prints a single JSON
object on stdout and exits `0`:

```json
{
  "ok": true,
  "skill": "style-extractor",
  "version": "0.1.0",
  "mode": "image",
  "data": {
    "language": "en",
    "facts": {
      "source": "parsed from file bytes",
      "path": "examples/sample_gradient.png",
      "byte_size": 107,
      "container": {"format": "PNG", "width": 24, "height": 15, "bit_depth": 8, "color_type": 2, "interlaced": false},
      "geometry": {"width": 24, "height": 15, "aspect_ratio": 1.6, "aspect_name": "16:10", "orientation": "landscape", "megapixels": 0.0},
      "palette": {"dominant_colors": [{"hex": "#2E62CE", "rgb": [46, 98, 206], "share": 0.2}], "sampled_pixels": 360, "brightness": 0.4875, "brightness_label": "mid-key", "saturation": 0.7189, "saturation_label": "vivid", "tone": "mid-key, vivid"}
    },
    "observations": {"composition": "five horizontal color bands stacked edge to edge, no visible subject"},
    "style_card": "A PNG image, 24x15 px (0.0 MP), landscape, ...",
    "style_prompt": "landscape 16:10 frame; composition ...; (Style, composition, and colour only; names no living artist and describes no copyrighted character.)",
    "missing": ["era", "camera"],
    "notes": ["Extraction only: this skill describes style; it does not generate an article or an image."]
  }
}
```

The `article` mode follows the same envelope with `data.metrics`,
`data.style_card`, `data.style_prompt`, and `data.evidence` (2-4 labelled
quotes from the source).

The bundled `examples/sample_gradient.png` is a real 24x15 truecolor PNG
written with `struct`/`zlib` (five solid-color horizontal bands) — it is not
a stub or placeholder; `style_extractor.py` decodes its actual pixel bytes.

## Error handling

The whole program is wrapped so a Python traceback is never printed. On any
failure the Skill prints a structured envelope and exits `1`:

```json
{
  "ok": false,
  "skill": "style-extractor",
  "version": "0.1.0",
  "error": {"code": "UNKNOWN_MODE", "message": "Unknown mode 'x'. Expected one of: article, image."}
}
```

Error codes:

- `BAD_INPUT` — input is not valid JSON, `text` is missing/empty for
  `article` mode, or `image` mode got neither `path` nor `observations`.
- `UNKNOWN_MODE` — `mode` is not `article` or `image`.
- `UNSUPPORTED_FORMAT` — the file at `path` isn't a parsable PNG/JPEG/GIF (or
  its header is truncated / its dimensions are invalid).
- `INTERNAL` — any unexpected failure (still returned as a clean envelope).

Success is `ok:true` + exit `0`; every error is `ok:false` + exit `1`.

## GitHub repo naming suggestion

`finchip-style-extractor-skill`
