#!/usr/bin/env python3
"""
FinChip Studio Skill: style-extractor

A self-contained, offline, zero-dependency STYLE EXTRACTION utility. Accepts a
single JSON object on stdin (or as a file argument) and dispatches on its
`mode` field:

- article: measure an article's writing style and synthesize a reusable
           style card + style prompt.
- image:   parse objective facts out of a real image file (PNG / JPEG / GIF)
           and merge them with semantic `observations` supplied by the
           calling multimodal agent.

HARD BOUNDARY — THIS SKILL ONLY EXTRACTS STYLE.
It never writes a similar article, never rewrites the source, and never
generates or renders an image. The output is a *description* of style that a
human or a separate generator may later choose to use.

Output envelope (deterministic):
  success -> {"ok": true,  "skill": ..., "version": ..., "mode": ..., "data": {...}}
  error   -> {"ok": false, "skill": ..., "version": ..., "error": {"code": ..., "message": ...}}
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import re
import struct
import sys
import unicodedata
import zlib
from typing import Any, Dict, List, Optional, Tuple

SKILL_NAME = "style-extractor"
SKILL_VERSION = "0.1.0"

VALID_MODES = ("article", "image")

EXTRACT_ONLY_NOTE = (
    "Extraction only: this skill describes style; it does not generate an "
    "article or an image."
)


class StyleError(Exception):
    """Raised for user-facing errors. `code` becomes the error envelope code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def round4(value: float) -> float:
    return round(value, 4)


def round2(value: float) -> float:
    return round(value, 2)


# ===========================================================================
# Language resources
# ===========================================================================

CJK_RE = re.compile(r"[一-鿿㐀-䶿]")
LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")
CJK_RUN_RE = re.compile(r"[一-鿿㐀-䶿]+")

# The ~470 most frequent modern Chinese characters. Used ONLY as the reference
# set for the documented "rare character" proxy metric; a character outside
# this set is counted as rare/technical.
COMMON_CJK = set(
    "的一是了我不人在他有这个上们来到时大地为子中你说生国年着就那和要她出也得里后自以会家可下而过天去能对小多然于心学么之都好看起发当没成只如事把还用第样道想作种开美总从无情己面最女但现前些所同日手又行意动方期它头经长儿回位分爱老因很给名法间斯知世什两次使身者被高已亲其进此话常与活正感"
    "见明问力理尔点文几定本公特做外孩相西果走将月十实向声车全信重三机工物气每并别真打太新比才便夫再书部水像眼等体却加电主界门利海受听表德少克代员许稜先口由死安写性马光白或住难望教命花结乐色更拉东神记处让母父应直字场平报友关放至张认接告入笑内英军候民岁往何度山觉路带万男边风解叫任金快原吃妈变通师立象数四失满战远格士音轻目条呢病始达深完今提求清王化空业思切怎非找片罗钱吗语元喜曾离飞科言干流欢约各即指合反题必该论交终林请医晚制球决传画保读运及则房早院量苦火布品近坐产答星精视五连司巴奇管类未朋且婚台夜青北队久乎越观落尽形影红爸百令周吧识步希亚术留市半热送兴造谈容极随演收首根讲整式取照办强石古华諣拿计您装似足双妻尼转诉米称丽客南领节衣站黑刻统断福城故历惊脸选包紧争另建维绝树系伤示愿持千史谁准联妇纪基买志静阿诗独复痛消社算义竟确酒需单治卡幸兰念举仅钟怕共毛句息功官待究跟穿室易游程号居考突皮哪费倒价图具刚脑永歌响商礼细专黄块脚味灵改据般破引食仍存众注笔甘睡"
)

ZH_STOPWORDS = set(
    "的 了 是 在 我 有 和 就 不 人 都 一 一个 上 也 很 到 说 要 去 你 会 着 没有 看 好 自己 这 那 "
    "但 而 以 之 于 与 及 或 把 被 给 让 从 对 为 却 还 又 再 更 最 已经 可以 因为 所以 如果 虽然 "
    "我们 你们 他们 它 他 她 什么 怎么 这样 那样 一些 一样 时候 一直 已 才 就是 不是 这个 那个 "
    "地 得 着 过 呢 吧 吗 啊 呀 嘛 里 中 上面 下面 其实 然后 而且 并且 因此 于是 这些 那些".split()
)

EN_STOPWORDS = set(
    "the a an and or but if then than that this these those of in on at to for from by with "
    "as is are was were be been being am do does did doing have has had having i you he she it "
    "we they me him her them my your his its our their not no so very just too also can could "
    "would should will shall may might must about into over under again more most other some "
    "such only own same s t don now here there when where who whom which what how why all any "
    "both each few nor out up down off between during before after above below because while".split()
)

# --- voice markers ---------------------------------------------------------

ZH_FIRST_PERSON = ["我们", "咱们", "我"]
ZH_SECOND_PERSON = ["你们", "您", "你"]
ZH_THIRD_PERSON = ["他们", "她们", "它们", "他", "她", "它"]

EN_FIRST_PERSON = ["i", "me", "my", "mine", "we", "us", "our", "ours"]
EN_SECOND_PERSON = ["you", "your", "yours"]
EN_THIRD_PERSON = ["he", "him", "his", "she", "her", "hers", "they", "them", "their", "theirs", "it", "its"]

EN_PAST_IRREGULAR = {
    "was", "were", "had", "did", "said", "went", "came", "took", "made", "saw",
    "got", "knew", "thought", "found", "gave", "told", "became", "began", "felt",
}
EN_PRESENT_MARKERS = {"is", "are", "am", "do", "does", "have", "has"}
EN_FUTURE_MARKERS = {"will", "shall"}

EN_IMPERATIVE_VERBS = {
    "use", "do", "make", "try", "take", "keep", "remember", "note", "avoid",
    "consider", "start", "stop", "let", "think", "look", "imagine", "write",
    "read", "ask", "build", "choose", "pick", "see", "give", "put", "check",
    "notice", "forget", "listen", "watch", "stay", "go", "come", "find",
}
ZH_IMPERATIVE_MARKERS = ["请", "别", "不要", "记住", "记得", "试试", "试着", "来吧", "去做", "务必", "千万"]

ZH_HEDGE = ["可能", "也许", "或许", "大概", "似乎", "好像", "应该", "我觉得", "我想", "大约", "多少有点", "某种程度"]
EN_HEDGE = ["maybe", "perhaps", "might", "could", "seems", "seem", "probably", "somewhat", "arguably", "roughly", "apparently", "sort of", "kind of", "i think"]

ZH_ASSERT = ["一定", "必须", "绝对", "永远", "肯定", "毫无疑问", "显然", "根本", "当然", "无疑", "从来"]
EN_ASSERT = ["must", "always", "never", "definitely", "certainly", "absolutely", "clearly", "obviously", "undoubtedly", "surely"]

ZH_EMOTIVE = [
    "爱", "恨", "痛", "喜欢", "难过", "温柔", "孤独", "害怕", "欢喜", "悲", "笑", "哭", "暖",
    "冷", "热", "香", "甜", "苦", "咸", "亮", "暗", "声音", "看见", "听见", "闻到", "触", "颤", "沉默",
]
EN_EMOTIVE = [
    "love", "hate", "pain", "lonely", "afraid", "joy", "grief", "warm", "cold",
    "bright", "dark", "sweet", "bitter", "loud", "quiet", "silence", "smell",
    "taste", "touch", "sound", "ache", "tender", "raw", "burn", "glow",
]

ZH_SIMILE = ["像", "如同", "仿佛", "好似", "犹如", "宛如", "似的", "好比"]
EN_SIMILE = ["like", "as if", "as though", "resembles", "reminds me of"]

ZH_RHETORICAL = ["难道", "岂", "不是吗", "何尝", "怎能", "又如何", "呢？", "呢?"]
EN_RHETORICAL = ["isn't it", "aren't we", "why not", "what if", "who hasn't", "don't we"]

BULLET_RE = re.compile(r"^\s*(?:[-*•·—]|\d+[.)、]|[一二三四五六七八九十]+[、.)])\s+")
PARENTHETICAL_RE = re.compile(r"（[^）]{1,80}）|\([^)]{1,80}\)")

SENTENCE_TERMINATORS = set("。！？!?…‼⁇")


# ===========================================================================
# Article mode — segmentation helpers
# ===========================================================================

def detect_language(text: str) -> str:
    """`zh` when CJK characters dominate the alphabetic mass, else `en`."""
    cjk = len(CJK_RE.findall(text))
    latin = len(LATIN_WORD_RE.findall(text))
    if cjk == 0 and latin == 0:
        raise StyleError("BAD_INPUT", "'text' contains no Chinese or Latin words to analyse.")
    return "zh" if cjk >= max(1, latin) * 0.5 else "en"


def split_paragraphs(text: str) -> List[str]:
    """Blank lines separate paragraphs; fall back to single newlines."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    if len(blocks) <= 1 and "\n" in text.strip():
        blocks = [b.strip() for b in text.split("\n") if b.strip()]
    return blocks


def split_sentences(text: str) -> List[str]:
    """Split on CJK/Latin terminators.

    A Latin '.' ends a sentence only when it is followed by whitespace or the
    end of the text and is not preceded by a digit (so '3.14' stays intact).
    """
    sentences: List[str] = []
    buffer: List[str] = []
    for index, char in enumerate(text):
        buffer.append(char)
        is_terminator = char in SENTENCE_TERMINATORS
        if char == ".":
            prev = text[index - 1] if index > 0 else ""
            nxt = text[index + 1] if index + 1 < len(text) else ""
            is_terminator = not prev.isdigit() and (nxt == "" or nxt.isspace())
        if is_terminator:
            nxt = text[index + 1] if index + 1 < len(text) else ""
            if nxt in SENTENCE_TERMINATORS or nxt == '"' or nxt == "”":
                continue
            chunk = "".join(buffer).strip()
            if chunk:
                sentences.append(chunk)
            buffer = []
    tail = "".join(buffer).strip()
    if tail:
        sentences.append(tail)
    return sentences


def count_units(text: str, lang: str) -> int:
    """CJK-aware length: Chinese characters count 1 each, Latin runs count as words."""
    if lang == "zh":
        return len(CJK_RE.findall(text)) + len(LATIN_WORD_RE.findall(text))
    return len(LATIN_WORD_RE.findall(text))


def tokenize(text: str, lang: str) -> List[str]:
    """Token stream for lexical statistics.

    Chinese has no whitespace boundaries and this skill ships no segmenter, so
    zh tokens are single CJK characters plus lowercased Latin words. English
    tokens are lowercased Latin words.
    """
    if lang == "zh":
        return CJK_RE.findall(text) + [w.lower() for w in LATIN_WORD_RE.findall(text)]
    return [w.lower() for w in LATIN_WORD_RE.findall(text)]


def count_occurrences(text: str, markers: List[str]) -> Tuple[int, List[str]]:
    """Total non-overlapping hits plus the markers that actually matched.

    Markers are consumed longest-first so that '我们' is not double-counted as '我'.
    """
    remaining = text
    total = 0
    matched: List[str] = []
    for marker in sorted(markers, key=len, reverse=True):
        hits = remaining.count(marker)
        if hits:
            total += hits
            matched.append(marker)
            remaining = remaining.replace(marker, "\x00")
    return total, matched


def count_word_list(tokens: List[str], words: List[str]) -> int:
    counter = collections.Counter(tokens)
    return sum(counter[w] for w in words if " " not in w)


def count_phrases(lowered_text: str, phrases: List[str]) -> Tuple[int, List[str]]:
    total = 0
    matched: List[str] = []
    for phrase in phrases:
        hits = lowered_text.count(phrase)
        if hits:
            total += hits
            matched.append(phrase)
    return total, matched


# ===========================================================================
# Article mode — metric blocks
# ===========================================================================

def build_structure(paragraphs: List[str], sentences: List[str], lang: str) -> Dict[str, Any]:
    lengths = [count_units(s, lang) for s in sentences]
    lengths = [n for n in lengths if n > 0]
    para_sentence_counts = [max(1, len(split_sentences(p))) for p in paragraphs]

    if not lengths:
        raise StyleError("BAD_INPUT", "'text' produced no measurable sentences.")

    stddev = 0.0
    if len(lengths) > 1:
        mean = sum(lengths) / len(lengths)
        stddev = math.sqrt(sum((n - mean) ** 2 for n in lengths) / (len(lengths) - 1))

    return {
        "paragraph_count": len(paragraphs),
        "sentence_count": len(sentences),
        "unit": "characters" if lang == "zh" else "words",
        "avg_sentence_length": round2(sum(lengths) / len(lengths)),
        "sentence_length_stddev": round2(stddev),
        "longest_sentence_length": max(lengths),
        "shortest_sentence_length": min(lengths),
        "avg_paragraph_length": round2(
            sum(count_units(p, lang) for p in paragraphs) / len(paragraphs)
        ) if paragraphs else 0.0,
        "avg_sentences_per_paragraph": round2(
            sum(para_sentence_counts) / len(para_sentence_counts)
        ) if para_sentence_counts else 0.0,
    }


def zh_content_words(text: str, limit: int) -> List[Dict[str, Any]]:
    """Pseudo-segmentation for Chinese: repeated 2/3-grams free of stopword chars.

    A bigram is dropped when it is fully contained in a trigram of equal count,
    which collapses '春天/天的' style overlaps into the longer unit.
    """
    stop_chars = set("".join(ZH_STOPWORDS))
    counts: Dict[str, int] = collections.Counter()
    for run in CJK_RUN_RE.findall(text):
        for size in (2, 3):
            for i in range(len(run) - size + 1):
                gram = run[i:i + size]
                if any(ch in stop_chars for ch in gram):
                    continue
                counts[gram] += 1

    repeated = {g: c for g, c in counts.items() if c >= 2}
    trigrams = {g: c for g, c in repeated.items() if len(g) == 3}
    kept = {
        g: c for g, c in repeated.items()
        if not (len(g) == 2 and any(g in t and c == tc for t, tc in trigrams.items()))
    }
    ordered = sorted(kept.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"word": g, "count": c} for g, c in ordered[:limit]]


def build_lexicon(text: str, tokens: List[str], lang: str, limit: int = 8) -> Dict[str, Any]:
    total = len(tokens)
    types = len(set(tokens))
    ttr = round4(types / total) if total else 0.0
    richness = round2(types / math.sqrt(total)) if total else 0.0

    if lang == "zh":
        top = zh_content_words(text, limit)
        rare = [t for t in tokens if CJK_RE.match(t) and t not in COMMON_CJK]
        rare_label = "characters outside the bundled ~470-char common set"
    else:
        counter = collections.Counter(t for t in tokens if t not in EN_STOPWORDS and len(t) >= 3)
        ordered = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
        top = [{"word": w, "count": c} for w, c in ordered[:limit]]
        rare = [t for t in tokens if len(t) >= 8]
        rare_label = "words of 8+ characters"

    return {
        "token_count": total,
        "type_count": types,
        "type_token_ratio": ttr,
        "vocabulary_richness": richness,
        "vocabulary_richness_formula": "Guiraud index = types / sqrt(tokens)",
        "top_content_words": top,
        "rare_word_ratio": round4(len(rare) / total) if total else 0.0,
        "rare_word_definition": rare_label,
    }


def build_rhythm(text: str, sentences: List[str]) -> Dict[str, Any]:
    punctuation = collections.Counter(
        ch for ch in text if unicodedata.category(ch).startswith("P")
    )
    non_space = sum(1 for ch in text if not ch.isspace())
    profile = sorted(punctuation.items(), key=lambda kv: (-kv[1], kv[0]))

    questions = sum(1 for s in sentences if s.rstrip().endswith(("？", "?")))
    exclamations = sum(1 for s in sentences if s.rstrip().endswith(("！", "!")))
    bullets = sum(1 for line in text.split("\n") if BULLET_RE.match(line))
    parentheticals = len(PARENTHETICAL_RE.findall(text))
    n = len(sentences) or 1

    return {
        "punctuation_profile": [{"mark": m, "count": c} for m, c in profile[:12]],
        "punctuation_total": sum(punctuation.values()),
        "punctuation_density": round4(sum(punctuation.values()) / non_space) if non_space else 0.0,
        "question_ratio": round4(questions / n),
        "exclamation_ratio": round4(exclamations / n),
        "bullet_line_count": bullets,
        "uses_lists": bullets > 0,
        "parenthetical_count": parentheticals,
    }


def build_voice(text: str, tokens: List[str], sentences: List[str], lang: str) -> Dict[str, Any]:
    lowered = text.lower()
    n = len(sentences) or 1

    if lang == "zh":
        first, _ = count_occurrences(text, ZH_FIRST_PERSON)
        second, _ = count_occurrences(text, ZH_SECOND_PERSON)
        third, _ = count_occurrences(text, ZH_THIRD_PERSON)
        hedge, hedge_hits = count_phrases(text, ZH_HEDGE)
        assertive, assert_hits = count_phrases(text, ZH_ASSERT)
        emotive, _ = count_phrases(text, ZH_EMOTIVE)
        imperative = sum(
            1 for s in sentences if any(m in s for m in ZH_IMPERATIVE_MARKERS)
        )
        tense = None
    else:
        first = count_word_list(tokens, EN_FIRST_PERSON)
        second = count_word_list(tokens, EN_SECOND_PERSON)
        third = count_word_list(tokens, EN_THIRD_PERSON)
        hedge, hedge_hits = count_phrases(lowered, EN_HEDGE)
        assertive, assert_hits = count_phrases(lowered, EN_ASSERT)
        emotive, _ = count_phrases(lowered, EN_EMOTIVE)
        imperative = sum(
            1 for s in sentences
            if (LATIN_WORD_RE.findall(s) or [""])[0].lower() in EN_IMPERATIVE_VERBS
        )
        past = sum(1 for t in tokens if t in EN_PAST_IRREGULAR or (t.endswith("ed") and len(t) > 4))
        present = sum(1 for t in tokens if t in EN_PRESENT_MARKERS)
        future = sum(1 for t in tokens if t in EN_FUTURE_MARKERS)
        dominant = max((past, "past"), (present, "present"), (future, "future"))[1]
        tense = {"past_markers": past, "present_markers": present,
                 "future_markers": future, "dominant": dominant if (past or present or future) else "unclear"}

    person_counts = [(first, "first"), (second, "second"), (third, "third")]
    dominant_person = max(person_counts)[1] if any(c for c, _ in person_counts) else "impersonal"
    total_units = len(tokens) or 1

    return {
        "person_markers": {"first": first, "second": second, "third": third},
        "dominant_person": dominant_person,
        "tense_hints": tense,
        "imperative_sentence_count": imperative,
        "imperative_ratio": round4(imperative / n),
        "hedging_count": hedge,
        "hedging_markers": hedge_hits,
        "assertive_count": assertive,
        "assertive_markers": assert_hits,
        "stance": ("assertive" if assertive > hedge else "hedged" if hedge > assertive else "balanced"),
        "emotive_sensory_count": emotive,
        "emotive_sensory_density": round4(emotive / total_units),
    }


def detect_parallelism(sentences: List[str], lang: str) -> Dict[str, Any]:
    """Adjacent sentences sharing an opening prefix signal parallel construction."""
    def prefix(sentence: str) -> str:
        if lang == "zh":
            chars = CJK_RE.findall(sentence)
            return "".join(chars[:2])
        words = LATIN_WORD_RE.findall(sentence.lower())
        return " ".join(words[:2])

    pairs = 0
    examples: List[str] = []
    for a, b in zip(sentences, sentences[1:]):
        pa, pb = prefix(a), prefix(b)
        if pa and pa == pb:
            pairs += 1
            if pa not in examples and len(examples) < 3:
                examples.append(pa)
    return {"parallel_pairs": pairs, "shared_openings": examples}


def build_devices(text: str, sentences: List[str], lang: str) -> Dict[str, Any]:
    lowered = text.lower()
    if lang == "zh":
        simile, simile_hits = count_phrases(text, ZH_SIMILE)
        rhetorical, rhetorical_hits = count_phrases(text, ZH_RHETORICAL)
        address, _ = count_occurrences(text, ZH_SECOND_PERSON)
    else:
        simile, simile_hits = count_phrases(lowered, EN_SIMILE)
        rhetorical, rhetorical_hits = count_phrases(lowered, EN_RHETORICAL)
        address = count_word_list(tokenize(text, "en"), EN_SECOND_PERSON)

    parallelism = detect_parallelism(sentences, lang)
    return {
        "simile_metaphor_count": simile,
        "simile_metaphor_markers": simile_hits,
        "rhetorical_question_count": rhetorical,
        "rhetorical_question_markers": rhetorical_hits,
        "parallelism": parallelism,
        "uses_parallelism": parallelism["parallel_pairs"] > 0,
        "direct_address_count": address,
        "uses_direct_address": address > 0,
    }


def build_readability(structure: Dict[str, Any], lexicon: Dict[str, Any]) -> Dict[str, Any]:
    index = 0.6 * structure["avg_sentence_length"] + 40.0 * lexicon["rare_word_ratio"]
    index = round2(index)
    if index < 12:
        band = "easy"
    elif index < 20:
        band = "moderate"
    elif index < 30:
        band = "demanding"
    else:
        band = "dense"
    return {
        "index": index,
        "band": band,
        "formula": "0.6 * avg_sentence_length + 40 * rare_word_ratio (a documented in-house proxy, not Flesch)",
    }


# ===========================================================================
# Article mode — synthesis (style card / prompt / evidence)
# ===========================================================================

def rhythm_label(structure: Dict[str, Any], lang: str) -> Tuple[str, str]:
    """(short-form label, descriptive phrase) for sentence-length rhythm."""
    avg = structure["avg_sentence_length"]
    short_cut, long_cut = (18, 32) if lang == "zh" else (12, 22)
    if avg < short_cut:
        pace = "short"
    elif avg < long_cut:
        pace = "medium"
    else:
        pace = "long"
    ratio = structure["sentence_length_stddev"] / avg if avg else 0.0
    varied = ratio >= 0.5
    return pace, ("varied" if varied else "even")


def article_style_card(lang: str, structure, lexicon, rhythm, voice, devices, readability) -> str:
    pace, variation = rhythm_label(structure, lang)
    unit = structure["unit"]
    mark_sep = "、" if lang == "zh" else ", "
    marks = mark_sep.join(p["mark"] for p in rhythm["punctuation_profile"][:4])

    if lang == "zh":
        pace_zh = {"short": "以短句为主", "medium": "句长适中", "long": "以长句为主"}[pace]
        var_zh = "长短交错、节奏起伏明显" if variation == "varied" else "句长均匀、节奏平稳"
        person_zh = {
            "first": "第一人称叙述（我/我们）",
            "second": "第二人称直呼读者（你/您）",
            "third": "第三人称叙述（他/她/它）",
            "impersonal": "无明显人称、偏客观陈述",
        }[voice["dominant_person"]]
        stance_zh = {"assertive": "语气笃定", "hedged": "语气克制、多留余地", "balanced": "语气介于笃定与保留之间"}[voice["stance"]]
        parts = [
            f"全文 {structure['paragraph_count']} 段、{structure['sentence_count']} 句，"
            f"平均每句 {structure['avg_sentence_length']} 字（最短 {structure['shortest_sentence_length']} 字，"
            f"最长 {structure['longest_sentence_length']} 字，标准差 {structure['sentence_length_stddev']}），"
            f"{pace_zh}，{var_zh}；平均每段 {structure['avg_sentences_per_paragraph']} 句。",
            f"{person_zh}（第一人称标记 {voice['person_markers']['first']} 处、"
            f"第二人称 {voice['person_markers']['second']} 处、第三人称 {voice['person_markers']['third']} 处），{stance_zh}"
            f"（笃定词 {voice['assertive_count']} 处、模糊词 {voice['hedging_count']} 处）。",
            f"用词丰富度 TTR {lexicon['type_token_ratio']}（Guiraud {lexicon['vocabulary_richness']}），"
            f"生僻字比例 {round2(lexicon['rare_word_ratio'] * 100)}%，"
            f"感官与情绪词密度 {round2(voice['emotive_sensory_density'] * 100)}%。",
            f"标点密度 {rhythm['punctuation_density']}，最常用 {marks}；"
            f"疑问句占比 {round2(rhythm['question_ratio'] * 100)}%，"
            f"感叹句占比 {round2(rhythm['exclamation_ratio'] * 100)}%，"
            f"括号插入语 {rhythm['parenthetical_count']} 处，"
            f"{'使用列表/分条' if rhythm['uses_lists'] else '不使用列表/分条'}。",
            f"修辞上，比喻类标记 {devices['simile_metaphor_count']} 处，"
            f"设问/反问标记 {devices['rhetorical_question_count']} 处，"
            f"排比或复沓 {devices['parallelism']['parallel_pairs']} 处，"
            f"{'有直接对读者说话的倾向' if devices['uses_direct_address'] else '基本不直接称呼读者'}。",
            f"可读性指数 {readability['index']}（{readability['band']}，"
            f"按 0.6×平均句长 + 40×生僻字比例 计算）。",
        ]
        return "".join(parts)

    pace_en = {"short": "leans on short sentences", "medium": "keeps sentences mid-length", "long": "favours long sentences"}[pace]
    var_en = "with a markedly varied, uneven rhythm" if variation == "varied" else "with an even, steady rhythm"
    person_en = {
        "first": "a first-person voice (I/we)",
        "second": "a second-person voice addressing the reader directly (you)",
        "third": "a third-person voice (he/she/they)",
        "impersonal": "an impersonal, largely objective voice",
    }[voice["dominant_person"]]
    stance_en = {"assertive": "an assertive stance", "hedged": "a hedged, qualifying stance", "balanced": "a stance balanced between assertion and qualification"}[voice["stance"]]
    tense_en = ""
    if voice["tense_hints"]:
        tense_en = f" Tense markers lean {voice['tense_hints']['dominant']}."

    return (
        f"Across {structure['paragraph_count']} paragraphs and {structure['sentence_count']} sentences the piece "
        f"{pace_en} (mean {structure['avg_sentence_length']} {unit}, min {structure['shortest_sentence_length']}, "
        f"max {structure['longest_sentence_length']}, sd {structure['sentence_length_stddev']}) {var_en}, "
        f"averaging {structure['avg_sentences_per_paragraph']} sentences per paragraph. "
        f"It uses {person_en} (first {voice['person_markers']['first']}, second {voice['person_markers']['second']}, "
        f"third {voice['person_markers']['third']}) and takes {stance_en} "
        f"({voice['assertive_count']} assertive vs {voice['hedging_count']} hedging markers).{tense_en} "
        f"Lexical spread is TTR {lexicon['type_token_ratio']} (Guiraud {lexicon['vocabulary_richness']}) with "
        f"{round2(lexicon['rare_word_ratio'] * 100)}% long/rare words and "
        f"{round2(voice['emotive_sensory_density'] * 100)}% emotive-sensory density. "
        f"Punctuation density is {rhythm['punctuation_density']}, most often {marks}; "
        f"{round2(rhythm['question_ratio'] * 100)}% of sentences are questions, "
        f"{round2(rhythm['exclamation_ratio'] * 100)}% exclamations, with "
        f"{rhythm['parenthetical_count']} parentheticals and "
        f"{'list formatting in use' if rhythm['uses_lists'] else 'no list formatting'}. "
        f"Figurative devices: {devices['simile_metaphor_count']} simile/metaphor markers, "
        f"{devices['rhetorical_question_count']} rhetorical-question markers, "
        f"{devices['parallelism']['parallel_pairs']} parallel openings, and "
        f"{'direct address to the reader' if devices['uses_direct_address'] else 'no direct address'}. "
        f"Readability proxy {readability['index']} ({readability['band']}), from "
        f"0.6 x mean sentence length + 40 x rare-word ratio."
    )


def article_style_prompt(lang: str, structure, lexicon, rhythm, voice, devices, readability) -> str:
    """A compact, reusable style instruction.

    Built ONLY from computed style features. No word, phrase, topic, or
    sentence from the source article is ever copied into this string.
    """
    pace, variation = rhythm_label(structure, lang)
    clauses: List[str] = []

    if lang == "zh":
        pace_map = {"short": "短句为主", "medium": "句长适中", "long": "长句为主"}
        clauses.append(f"{pace_map[pace]}（平均约 {int(round(structure['avg_sentence_length']))} 字）")
        clauses.append("长短句交错、节奏有起伏" if variation == "varied" else "句长均匀、节奏平稳")
        clauses.append({
            "first": "第一人称写作",
            "second": "第二人称直接对读者说话",
            "third": "第三人称叙述",
            "impersonal": "不出现人称、客观陈述",
        }[voice["dominant_person"]])
        clauses.append({"assertive": "语气笃定、少留余地", "hedged": "语气克制、多用限定词", "balanced": "语气张弛均衡"}[voice["stance"]])
        clauses.append(f"每段约 {int(round(structure['avg_sentences_per_paragraph']))} 句")
        if devices["simile_metaphor_count"] >= 2:
            clauses.append("多用比喻")
        if rhythm["question_ratio"] >= 0.1 or devices["rhetorical_question_count"] >= 1:
            clauses.append("穿插设问或反问")
        if rhythm["exclamation_ratio"] >= 0.1:
            clauses.append("适度使用感叹句")
        else:
            clauses.append("少用感叹号")
        if devices["uses_parallelism"]:
            clauses.append("使用排比或句式复沓")
        if voice["imperative_ratio"] >= 0.15:
            clauses.append("夹带祈使句、带动作指令")
        if voice["emotive_sensory_density"] >= 0.02:
            clauses.append("多用感官与情绪词")
        else:
            clauses.append("情绪词克制")
        clauses.append("使用列表分条" if rhythm["uses_lists"] else "不使用列表分条")
        if rhythm["parenthetical_count"] >= 2:
            clauses.append("穿插括号补充说明")
        clauses.append(f"用词{'偏书面、含较多生僻字' if lexicon['rare_word_ratio'] >= 0.08 else '偏口语、以常用字为主'}")
        clauses.append(f"整体可读性{readability['band']}")
        return "，".join(clauses) + "。（仅描述文体风格，不含任何原文主题或内容。）"

    pace_map = {"short": "short sentences", "medium": "mid-length sentences", "long": "long sentences"}
    clauses.append(f"{pace_map[pace]} (mean ~{int(round(structure['avg_sentence_length']))} words)")
    clauses.append("varied sentence lengths for an uneven rhythm" if variation == "varied" else "even sentence lengths for a steady rhythm")
    clauses.append({
        "first": "first-person voice",
        "second": "second-person voice speaking straight to the reader",
        "third": "third-person voice",
        "impersonal": "impersonal, no personal pronouns",
    }[voice["dominant_person"]])
    clauses.append({"assertive": "assertive tone", "hedged": "hedged, qualifying tone", "balanced": "balanced tone"}[voice["stance"]])
    if voice["tense_hints"] and voice["tense_hints"]["dominant"] != "unclear":
        clauses.append(f"predominantly {voice['tense_hints']['dominant']} tense")
    clauses.append(f"paragraphs of about {int(round(structure['avg_sentences_per_paragraph']))} sentences")
    if devices["simile_metaphor_count"] >= 2:
        clauses.append("frequent simile and metaphor")
    if rhythm["question_ratio"] >= 0.1 or devices["rhetorical_question_count"] >= 1:
        clauses.append("occasional rhetorical questions")
    clauses.append("some exclamations" if rhythm["exclamation_ratio"] >= 0.1 else "few or no exclamation marks")
    if devices["uses_parallelism"]:
        clauses.append("parallel sentence openings")
    if voice["imperative_ratio"] >= 0.15:
        clauses.append("imperative sentences giving direction")
    clauses.append("rich sensory and emotive wording" if voice["emotive_sensory_density"] >= 0.02 else "restrained emotive wording")
    clauses.append("list formatting" if rhythm["uses_lists"] else "prose only, no lists")
    if rhythm["parenthetical_count"] >= 2:
        clauses.append("parenthetical asides")
    clauses.append("formal diction with long/rare words" if lexicon["rare_word_ratio"] >= 0.12 else "plain, common diction")
    clauses.append(f"overall {readability['band']} readability")
    return "; ".join(clauses) + ". (Style only — contains no topic or content from the source.)"


def trim_quote(sentence: str, lang: str) -> str:
    limit = 60 if lang == "zh" else 120
    flat = " ".join(sentence.split())
    return flat if len(flat) <= limit else flat[:limit].rstrip() + "…"


def article_evidence(sentences: List[str], lang: str, devices: Dict[str, Any]) -> List[Dict[str, str]]:
    """2-4 short quotes, each labelled with the trait it demonstrates."""
    if not sentences:
        return []
    lengths = [(count_units(s, lang), i) for i, s in enumerate(sentences)]
    lengths.sort()
    picks: List[Tuple[str, int]] = []

    def add(label: str, index: int) -> None:
        if index is not None and all(index != i for _, i in picks) and len(picks) < 4:
            picks.append((label, index))

    add("shortest_sentence", lengths[0][1])
    add("longest_sentence", lengths[-1][1])

    simile_markers = ZH_SIMILE if lang == "zh" else EN_SIMILE
    for i, s in enumerate(sentences):
        haystack = s if lang == "zh" else s.lower()
        if any(m in haystack for m in simile_markers):
            add("simile_or_metaphor", i)
            break

    for i, s in enumerate(sentences):
        if s.rstrip().endswith(("？", "?")):
            add("question", i)
            break

    if len(picks) < 2:
        add("representative_opening", 0)

    picks.sort(key=lambda item: item[1])
    return [{"trait": label, "quote": trim_quote(sentences[i], lang)} for label, i in picks]


def mode_article(obj: Dict[str, Any]) -> Dict[str, Any]:
    text = obj.get("text")
    if not isinstance(text, str) or text.strip() == "":
        raise StyleError("BAD_INPUT", "Missing required field 'text' (a non-empty string).")

    lang_opt = obj.get("lang", "auto")
    if lang_opt not in ("auto", "zh", "en"):
        raise StyleError("BAD_INPUT", "'lang' must be one of 'auto', 'zh', 'en'.")
    lang = detect_language(text) if lang_opt == "auto" else lang_opt

    paragraphs = split_paragraphs(text)
    sentences = split_sentences(text)
    if not sentences:
        raise StyleError("BAD_INPUT", "'text' produced no measurable sentences.")
    tokens = tokenize(text, lang)

    structure = build_structure(paragraphs, sentences, lang)
    lexicon = build_lexicon(text, tokens, lang)
    rhythm = build_rhythm(text, sentences)
    voice = build_voice(text, tokens, sentences, lang)
    devices = build_devices(text, sentences, lang)
    readability = build_readability(structure, lexicon)

    return {
        "language": lang,
        "language_detection": "explicit" if lang_opt != "auto" else "auto",
        "metrics": {
            "structure": structure,
            "lexicon": lexicon,
            "rhythm": rhythm,
            "voice": voice,
            "devices": devices,
            "readability": readability,
        },
        "style_card": article_style_card(lang, structure, lexicon, rhythm, voice, devices, readability),
        "style_prompt": article_style_prompt(lang, structure, lexicon, rhythm, voice, devices, readability),
        "evidence": article_evidence(sentences, lang, devices),
        "notes": [EXTRACT_ONLY_NOTE,
                  "style_prompt is assembled from computed features only and carries no source content."],
    }


# ===========================================================================
# Image mode — container parsing (stdlib only, real bytes)
# ===========================================================================

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SOF_MARKERS = {
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
}
JPEG_STANDALONE = {0xD8, 0xD9} | set(range(0xD0, 0xD8))

ASPECT_NAMES = [
    ("1:1", 1 / 1), ("5:4", 5 / 4), ("4:3", 4 / 3), ("3:2", 3 / 2),
    ("16:10", 16 / 10), ("16:9", 16 / 9), ("2:1", 2 / 1), ("21:9", 21 / 9),
    ("4:5", 4 / 5), ("3:4", 3 / 4), ("2:3", 2 / 3),
    ("10:16", 10 / 16), ("9:16", 9 / 16), ("1:2", 1 / 2),
]


def read_image_bytes(path: str) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        raise StyleError("BAD_INPUT", f"Could not read image file: {exc}")


def parse_png_header(data: bytes) -> Dict[str, Any]:
    if len(data) < 33 or data[12:16] != b"IHDR":
        raise StyleError("UNSUPPORTED_FORMAT", "PNG signature found but the IHDR chunk is missing or truncated.")
    width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", data[16:29])
    return {
        "format": "PNG",
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "interlaced": interlace != 0,
    }


def parse_jpeg_header(data: bytes) -> Dict[str, Any]:
    """Walk the JPEG marker chain to the first SOF segment."""
    index = 2
    limit = len(data)
    while index + 3 < limit:
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker == 0xFF:
            index += 1
            continue
        if marker in JPEG_STANDALONE:
            index += 2
            continue
        if index + 4 > limit:
            break
        seg_len = struct.unpack(">H", data[index + 2:index + 4])[0]
        if marker in JPEG_SOF_MARKERS:
            if index + 9 > limit:
                break
            precision, height, width = struct.unpack(">BHH", data[index + 4:index + 9])
            return {
                "format": "JPEG",
                "width": width,
                "height": height,
                "bit_depth": precision,
                "sof_marker": f"0x{marker:02X}",
                "progressive": marker == 0xC2,
            }
        index += 2 + max(seg_len, 2)
    raise StyleError("UNSUPPORTED_FORMAT", "JPEG signature found but no SOF frame header could be parsed.")


def parse_gif_header(data: bytes) -> Dict[str, Any]:
    if len(data) < 10:
        raise StyleError("UNSUPPORTED_FORMAT", "GIF signature found but the logical screen descriptor is truncated.")
    width, height = struct.unpack("<HH", data[6:10])
    return {
        "format": "GIF",
        "width": width,
        "height": height,
        "gif_version": data[3:6].decode("ascii", "replace"),
    }


def parse_container(data: bytes) -> Dict[str, Any]:
    if data.startswith(PNG_SIGNATURE):
        return parse_png_header(data)
    if data.startswith(b"\xff\xd8"):
        return parse_jpeg_header(data)
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return parse_gif_header(data)
    raise StyleError(
        "UNSUPPORTED_FORMAT",
        "Unsupported image format. This skill parses PNG, JPEG, and GIF headers only.",
    )


def aspect_summary(width: int, height: int) -> Dict[str, Any]:
    if width <= 0 or height <= 0:
        raise StyleError("UNSUPPORTED_FORMAT", "Image reports a zero or negative dimension.")
    ratio = width / height
    if abs(ratio - 1.0) < 0.02:
        orientation = "square"
    elif ratio > 1.0:
        orientation = "landscape"
    else:
        orientation = "portrait"

    best_name, best_delta = None, None
    for name, value in ASPECT_NAMES:
        delta = abs(ratio - value) / value
        if best_delta is None or delta < best_delta:
            best_name, best_delta = name, delta
    if best_delta is not None and best_delta > 0.03:
        divisor = math.gcd(width, height)
        rw, rh = width // divisor, height // divisor
        best_name = f"{rw}:{rh}" if max(rw, rh) <= 40 else f"{round2(ratio)}:1"

    return {
        "width": width,
        "height": height,
        "aspect_ratio": round4(ratio),
        "aspect_name": best_name,
        "orientation": orientation,
        "megapixels": round2(width * height / 1_000_000),
    }


# ===========================================================================
# Image mode — PNG pixel decoding + palette
# ===========================================================================

PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
MAX_PALETTE_SAMPLES = 4096


def png_chunks(data: bytes):
    """Yield (chunk_type, payload) walking the PNG chunk chain."""
    index = len(PNG_SIGNATURE)
    limit = len(data)
    while index + 8 <= limit:
        length = struct.unpack(">I", data[index:index + 4])[0]
        ctype = data[index + 4:index + 8]
        payload = data[index + 8:index + 8 + length]
        yield ctype, payload
        index += 12 + length
        if ctype == b"IEND":
            break


def unfilter_scanlines(raw: bytes, width: int, height: int, bpp: int) -> List[bytearray]:
    """Reverse the five PNG per-scanline filters. 8-bit, non-interlaced only."""
    stride = width * bpp
    lines: List[bytearray] = []
    previous = bytearray(stride)
    pos = 0
    for _ in range(height):
        if pos + 1 + stride > len(raw):
            raise StyleError("INTERNAL", "PNG pixel stream is shorter than the declared image size.")
        filter_type = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if filter_type == 1:  # Sub
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif filter_type == 2:  # Up
            for i in range(stride):
                line[i] = (line[i] + previous[i]) & 0xFF
        elif filter_type == 3:  # Average
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif filter_type == 4:  # Paeth
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = previous[i]
                c = previous[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pred) & 0xFF
        elif filter_type != 0:
            raise StyleError("INTERNAL", f"Unknown PNG scanline filter type {filter_type}.")
        lines.append(line)
        previous = line
    return lines


def sample_png_pixels(data: bytes, header: Dict[str, Any]) -> Optional[List[Tuple[int, int, int]]]:
    """Decode a PNG and return up to MAX_PALETTE_SAMPLES RGB pixels.

    Returns None when the variant is outside the supported subset
    (interlaced, or a bit depth other than 8).
    """
    if header["interlaced"] or header["bit_depth"] != 8:
        return None
    color_type = header["color_type"]
    if color_type not in PNG_CHANNELS:
        return None

    idat = b"".join(payload for ctype, payload in png_chunks(data) if ctype == b"IDAT")
    if not idat:
        return None
    plte = b""
    for ctype, payload in png_chunks(data):
        if ctype == b"PLTE":
            plte = payload
            break
    if color_type == 3 and not plte:
        return None

    try:
        raw = zlib.decompress(idat)
    except zlib.error as exc:
        raise StyleError("INTERNAL", f"Could not inflate the PNG pixel stream: {exc}")

    width, height = header["width"], header["height"]
    bpp = PNG_CHANNELS[color_type]
    lines = unfilter_scanlines(raw, width, height, bpp)

    total = width * height
    step = max(1, int(math.ceil(total / MAX_PALETTE_SAMPLES)))
    pixels: List[Tuple[int, int, int]] = []
    flat_index = 0
    for line in lines:
        for x in range(width):
            if flat_index % step == 0:
                offset = x * bpp
                if color_type in (0, 4):
                    grey = line[offset]
                    pixels.append((grey, grey, grey))
                elif color_type in (2, 6):
                    pixels.append((line[offset], line[offset + 1], line[offset + 2]))
                else:  # color_type 3, indexed
                    entry = line[offset] * 3
                    if entry + 2 < len(plte):
                        pixels.append((plte[entry], plte[entry + 1], plte[entry + 2]))
            flat_index += 1
    return pixels


def summarize_palette(pixels: List[Tuple[int, int, int]], top: int = 5) -> Dict[str, Any]:
    """Bucket pixels into a 32-level-per-channel grid and rank the buckets."""
    buckets: Dict[Tuple[int, int, int], List[int]] = collections.defaultdict(lambda: [0, 0, 0, 0])
    for r, g, b in pixels:
        key = (r // 32, g // 32, b // 32)
        acc = buckets[key]
        acc[0] += r
        acc[1] += g
        acc[2] += b
        acc[3] += 1

    total = len(pixels) or 1
    ranked = sorted(
        buckets.items(),
        key=lambda kv: (-kv[1][3], kv[0]),
    )
    palette = []
    for _key, (sr, sg, sb, count) in ranked[:top]:
        r, g, b = round(sr / count), round(sg / count), round(sb / count)
        palette.append({
            "hex": "#{:02X}{:02X}{:02X}".format(r, g, b),
            "rgb": [r, g, b],
            "share": round4(count / total),
        })

    luma_values = [(0.299 * r + 0.587 * g + 0.114 * b) / 255.0 for r, g, b in pixels]
    sat_values = []
    for r, g, b in pixels:
        hi, lo = max(r, g, b), min(r, g, b)
        sat_values.append((hi - lo) / hi if hi else 0.0)

    brightness = sum(luma_values) / len(luma_values)
    saturation = sum(sat_values) / len(sat_values)
    if brightness < 0.25:
        brightness_label = "dark"
    elif brightness < 0.45:
        brightness_label = "dim"
    elif brightness < 0.7:
        brightness_label = "mid-key"
    else:
        brightness_label = "bright"
    if saturation < 0.15:
        saturation_label = "near-monochrome"
    elif saturation < 0.35:
        saturation_label = "muted"
    elif saturation < 0.6:
        saturation_label = "moderately saturated"
    else:
        saturation_label = "vivid"

    return {
        "dominant_colors": palette,
        "sampled_pixels": len(pixels),
        "brightness": round4(brightness),
        "brightness_label": brightness_label,
        "saturation": round4(saturation),
        "saturation_label": saturation_label,
        "tone": f"{brightness_label}, {saturation_label}",
    }


# ===========================================================================
# Image mode — observation merge + synthesis
# ===========================================================================

OBSERVATION_FIELDS = (
    "composition", "subject", "lighting", "color_mood", "medium", "era", "texture", "camera",
)

OBSERVATION_LABELS_EN = {
    "composition": "composition",
    "subject": "subject treatment",
    "lighting": "lighting",
    "color_mood": "colour mood",
    "medium": "medium",
    "era": "period feel",
    "texture": "texture",
    "camera": "camera / lens",
}

OBSERVATION_LABELS_ZH = {
    "composition": "构图",
    "subject": "主体处理",
    "lighting": "光线",
    "color_mood": "色彩氛围",
    "medium": "媒介",
    "era": "年代感",
    "texture": "质感",
    "camera": "镜头/机位",
}


def normalize_observations(raw: Any) -> Tuple[Dict[str, str], List[str]]:
    if raw is None:
        return {}, []
    if not isinstance(raw, dict):
        raise StyleError("BAD_INPUT", "'observations' must be a JSON object of short descriptive strings.")
    kept: Dict[str, str] = {}
    unknown: List[str] = []
    for key in OBSERVATION_FIELDS:
        if key in raw and raw[key] is not None:
            value = raw[key]
            if not isinstance(value, str) or value.strip() == "":
                raise StyleError("BAD_INPUT", f"'observations.{key}' must be a non-empty string.")
            kept[key] = value.strip()
    for key in raw:
        if key not in OBSERVATION_FIELDS:
            unknown.append(str(key))
    return kept, sorted(unknown)


def image_language(lang_opt: str, observations: Dict[str, str]) -> str:
    if lang_opt in ("zh", "en"):
        return lang_opt
    joined = " ".join(observations.values())
    return "zh" if CJK_RE.search(joined) else "en"


def image_style_card(lang: str, facts: Dict[str, Any], observations: Dict[str, str]) -> str:
    geo = facts["geometry"]
    palette = facts.get("palette")

    if lang == "zh":
        parts = [
            f"这是一张 {facts['container']['format']} 图，{geo['width']}×{geo['height']} 像素"
            f"（{geo['megapixels']} 百万像素），{'方形' if geo['orientation'] == 'square' else ('横构图' if geo['orientation'] == 'landscape' else '竖构图')}，"
            f"画幅比约 {geo['aspect_name']}（{geo['aspect_ratio']}）。"
        ]
        if palette:
            colors = "、".join(f"{c['hex']}（{round2(c['share'] * 100)}%）" for c in palette["dominant_colors"])
            tone_zh = {
                "dark": "整体偏暗", "dim": "偏低调", "mid-key": "中间调", "bright": "整体明亮",
            }[palette["brightness_label"]]
            sat_zh = {
                "near-monochrome": "近乎单色", "muted": "色彩偏灰", "moderately saturated": "饱和度中等", "vivid": "色彩浓烈",
            }[palette["saturation_label"]]
            parts.append(
                f"取样 {palette['sampled_pixels']} 个像素后，主色为 {colors}；"
                f"亮度 {palette['brightness']}（{tone_zh}），饱和度 {palette['saturation']}（{sat_zh}）。"
            )
        elif facts["container"]["format"] in ("JPEG", "GIF"):
            parts.append("该格式无法用标准库解码像素，主色需由多模态调用方观察后补充。")
        if observations:
            described = "；".join(
                f"{OBSERVATION_LABELS_ZH[k]}：{observations[k]}" for k in OBSERVATION_FIELDS if k in observations
            )
            parts.append(f"调用方观察到——{described}。")
        else:
            parts.append("尚未提供语义观察，风格描述仅基于文件的客观事实。")
        parts.append("以上仅为风格描述，本技能不生成任何图像。")
        return "".join(parts)

    parts = [
        f"A {facts['container']['format']} image, {geo['width']}x{geo['height']} px "
        f"({geo['megapixels']} MP), {geo['orientation']}, at roughly {geo['aspect_name']} "
        f"({geo['aspect_ratio']})."
    ]
    if palette:
        colors = ", ".join(f"{c['hex']} ({round2(c['share'] * 100)}%)" for c in palette["dominant_colors"])
        parts.append(
            f" From {palette['sampled_pixels']} sampled pixels the dominant palette is {colors}; "
            f"brightness {palette['brightness']} ({palette['brightness_label']}) and saturation "
            f"{palette['saturation']} ({palette['saturation_label']})."
        )
    elif facts["container"]["format"] in ("JPEG", "GIF"):
        parts.append(" Pixels cannot be decoded from this format with the standard library, so the palette must come from the calling agent's observation.")
    if observations:
        described = "; ".join(
            f"{OBSERVATION_LABELS_EN[k]}: {observations[k]}" for k in OBSERVATION_FIELDS if k in observations
        )
        parts.append(f" The calling agent observes — {described}.")
    else:
        parts.append(" No semantic observations were supplied, so this description rests on file facts alone.")
    parts.append(" This is a style description only; the skill generates no image.")
    return "".join(parts)


def image_style_prompt(lang: str, facts: Dict[str, Any], observations: Dict[str, str]) -> str:
    geo = facts["geometry"]
    palette = facts.get("palette")
    clauses: List[str] = []

    if lang == "zh":
        clauses.append(f"{'方形' if geo['orientation'] == 'square' else ('横构图' if geo['orientation'] == 'landscape' else '竖构图')} {geo['aspect_name']} 画幅")
        for key in ("composition", "subject", "lighting", "color_mood", "medium", "era", "texture", "camera"):
            if key in observations:
                clauses.append(f"{OBSERVATION_LABELS_ZH[key]}{observations[key]}")
        if palette:
            hexes = "、".join(c["hex"] for c in palette["dominant_colors"][:4])
            tone_zh = {"dark": "暗调", "dim": "低调", "mid-key": "中间调", "bright": "明亮"}[palette["brightness_label"]]
            sat_zh = {"near-monochrome": "近单色", "muted": "低饱和", "moderately saturated": "中饱和", "vivid": "高饱和"}[palette["saturation_label"]]
            clauses.append(f"主色板 {hexes}")
            clauses.append(f"{tone_zh}、{sat_zh}")
        return "，".join(clauses) + "。（仅描述风格、构图与色彩；不指名任何在世艺术家，不描述受版权保护的角色。）"

    clauses.append(f"{geo['orientation']} {geo['aspect_name']} frame")
    for key in ("composition", "subject", "lighting", "color_mood", "medium", "era", "texture", "camera"):
        if key in observations:
            clauses.append(f"{OBSERVATION_LABELS_EN[key]} {observations[key]}")
    if palette:
        hexes = ", ".join(c["hex"] for c in palette["dominant_colors"][:4])
        clauses.append(f"palette of {hexes}")
        clauses.append(f"{palette['brightness_label']} and {palette['saturation_label']}")
    return "; ".join(clauses) + ". (Style, composition, and colour only; names no living artist and describes no copyrighted character.)"


def mode_image(obj: Dict[str, Any]) -> Dict[str, Any]:
    path = obj.get("path")
    observations, unknown_keys = normalize_observations(obj.get("observations"))

    if path is None and not observations:
        raise StyleError(
            "BAD_INPUT",
            "Provide 'path' (a local image file), 'observations', or both. "
            "With neither there is nothing to extract.",
        )
    if path is not None and (not isinstance(path, str) or path.strip() == ""):
        raise StyleError("BAD_INPUT", "'path' must be a non-empty string when provided.")

    lang_opt = obj.get("lang", "auto")
    if lang_opt not in ("auto", "zh", "en"):
        raise StyleError("BAD_INPUT", "'lang' must be one of 'auto', 'zh', 'en'.")
    lang = image_language(lang_opt, observations)

    notes: List[str] = [EXTRACT_ONLY_NOTE]
    if unknown_keys:
        notes.append("Ignored unrecognised observation keys: " + ", ".join(unknown_keys) + ".")

    facts: Dict[str, Any]
    if path is not None:
        data = read_image_bytes(path)
        if not data:
            raise StyleError("BAD_INPUT", f"Image file is empty: {path}")
        container = parse_container(data)
        geometry = aspect_summary(container["width"], container["height"])
        facts = {
            "source": "parsed from file bytes",
            "path": path,
            "byte_size": len(data),
            "container": container,
            "geometry": geometry,
            "palette": None,
        }
        if container["format"] == "PNG":
            pixels = sample_png_pixels(data, container)
            if pixels:
                facts["palette"] = summarize_palette(pixels)
            else:
                notes.append(
                    "PNG palette unavailable: only non-interlaced 8-bit PNGs are decodable here. "
                    "Supply color_mood in observations instead."
                )
        else:
            notes.append(
                f"{container['format']} palette is null by design — the standard library cannot decode "
                f"{container['format']} pixels. Supply color_mood in observations instead."
            )
    else:
        facts = {
            "source": "no file supplied",
            "path": None,
            "byte_size": None,
            "container": None,
            "geometry": None,
            "palette": None,
        }
        notes.append("No 'path' given, so no objective file facts were parsed; the card rests on observations alone.")

    missing = [f for f in OBSERVATION_FIELDS if f not in observations]

    if facts["geometry"] is None:
        if lang == "zh":
            card = ("未提供图片文件，以下描述完全来自调用方的观察：" + "；".join(
                f"{OBSERVATION_LABELS_ZH[k]}：{observations[k]}" for k in OBSERVATION_FIELDS if k in observations
            ) + "。以上仅为风格描述，本技能不生成任何图像。")
            prompt = "，".join(
                f"{OBSERVATION_LABELS_ZH[k]}{observations[k]}" for k in OBSERVATION_FIELDS if k in observations
            ) + "。（仅描述风格、构图与色彩；不指名任何在世艺术家，不描述受版权保护的角色。）"
        else:
            card = ("No image file was supplied, so this description comes entirely from the calling agent: " + "; ".join(
                f"{OBSERVATION_LABELS_EN[k]}: {observations[k]}" for k in OBSERVATION_FIELDS if k in observations
            ) + ". This is a style description only; the skill generates no image.")
            prompt = "; ".join(
                f"{OBSERVATION_LABELS_EN[k]} {observations[k]}" for k in OBSERVATION_FIELDS if k in observations
            ) + ". (Style, composition, and colour only; names no living artist and describes no copyrighted character.)"
    else:
        card = image_style_card(lang, facts, observations)
        prompt = image_style_prompt(lang, facts, observations)

    return {
        "language": lang,
        "facts": facts,
        "observations": observations,
        "style_card": card,
        "style_prompt": prompt,
        "missing": missing,
        "notes": notes,
    }


# ===========================================================================
# Dispatch / envelope
# ===========================================================================

DISPATCH = {
    "article": mode_article,
    "image": mode_image,
}


def run(obj: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(obj, dict):
        raise StyleError("BAD_INPUT", "Input must be a single JSON object.")
    mode = obj.get("mode")
    if mode is None:
        raise StyleError("BAD_INPUT", "Missing required field 'mode'.")
    if mode not in VALID_MODES:
        raise StyleError(
            "UNKNOWN_MODE",
            f"Unknown mode '{mode}'. Expected one of: {', '.join(VALID_MODES)}.",
        )
    data = DISPATCH[mode](obj)
    return {
        "ok": True,
        "skill": SKILL_NAME,
        "version": SKILL_VERSION,
        "mode": mode,
        "data": data,
    }


def read_input(path: Optional[str]) -> Dict[str, Any]:
    if path:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = fh.read()
        except OSError as exc:
            raise StyleError("BAD_INPUT", f"Could not read input file: {exc}")
    else:
        raw = sys.stdin.read()
    if raw.strip() == "":
        raise StyleError("BAD_INPUT", "No input provided (empty stdin/file).")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StyleError("BAD_INPUT", f"Input is not valid JSON: {exc}")


def emit_error(code: str, message: str) -> None:
    envelope = {
        "ok": False,
        "skill": SKILL_NAME,
        "version": SKILL_VERSION,
        "error": {"code": code, "message": message},
    }
    print(json.dumps(envelope, ensure_ascii=False))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="style_extractor.py",
        description=(
            "FinChip Studio style-extractor: extract a reusable style card and style "
            "prompt from an article or an image. Extraction only — never generates content."
        ),
    )
    parser.add_argument(
        "input",
        nargs="?",
        default=None,
        help="Path to a JSON input file. If omitted, the JSON object is read from stdin.",
    )
    try:
        args = parser.parse_args(argv)
        obj = read_input(args.input)
        result = run(obj)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except StyleError as exc:
        emit_error(exc.code, exc.message)
        return 1
    except Exception as exc:  # noqa: BLE001 - never leak a traceback
        emit_error("INTERNAL", f"Unexpected error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
