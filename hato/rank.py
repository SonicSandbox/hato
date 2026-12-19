# -*- coding: utf-8 -*-
"""
Candidate ranking -- who is TRIED first, never who is right
(spec/02-data-model.md §Candidate ranking, spec/06-edge-cases.md §2, RUNBOOK 3b).

    ranking = rank(alignment.per_video[path], allow_ai=False, seen_groups=frozenset())
    print(explain(ranking))

FILTERS first -- a filter is not a rank, and nothing below can rescue a file it removes:
    AI-generated          unless allow_ai. ⚠ An AI `.ass` is still excluded.
    tagged non-Japanese   timing cannot tell a Chinese subtitle from a Japanese
                          one (orchestrator ruling 5; measured: 1 of 233,877 names)
    a duplicate name      the same file offered twice is tried once
    not the preferred     ⭐ RUNBOOK 9a, RULED 2026-09-23 -- with the fallback OFF
      format              only the preferred kind is ever downloaded. Kept apart
                          in `Ranking.other_format` too, because an episode whose
                          EVERY file is the other kind is on jimaku, and must never
                          be told it is not (`hato/formats.py`)

THE KEY, each part compared only when every part above it is equal:
    0 known       a number the alignment KNOWS before a guessed one, whatever format
    1 format      ⭐ the PREFERRED family first -- `.ass` (with `.ssa`) unless the
                  person chose `.srt` (9a). With `.ass` preferred this is the
                  2026-09-17 ruling, above everything, "even if it has chinese":
                  .ass, then .ssa, then .srt, then the rest, and inside "the rest"
                  BY EXTENSION. ⚠ The extension is part of the key and not
                  decoration: without it a .vtt and a .sup shared one rank and
                  were ordered by SIZE, which part 6 says never happens.
    1b favourite  ⭐ LAYER 16 (16k, fork 3): a FAVOURITE release group's file first
                  (`favourite_groups`, NanakoRaws by default), in the order the
                  person listed them -- AFTER the format (a favourite's `.srt` waits
                  behind another group's `.ass`: the 2026-09-17 ruling stays on top),
                  BEFORE the language (or NanakoRaws' untagged file still lost to
                  Haruhana's `[JPN]` one -- the case Sonic named). Matched as Layer
                  15's same provider (`untimed.provider`). Empty: 1.0.9's order.
    2 language    Japanese only, then untagged, then Japanese plus another language
    3 fit         range, overlap, literal, guess (hato/episodes.py QUALITIES)
    4 coverage    the larger share of its release that fitted -- partial fits only
    5 agreement   ⭐ the offset both sides already name (0, or a literal number)
                  before a re-numbered one. Nothing used this, and a release whose
                  only merit was being the same LENGTH as the folder took #1 from
                  one that covered the folder at its own numbers.
    6 version     the higher release version (`06v2` over `06`)
    7 size        bigger first. ⚠ NEVER across a format or a language class --
                  the dual-language file is ~2x the size BECAUSE it carries a
                  second language, and an .ass carries style headers an .srt does
                  not. Parts 1 and 2 sit above it, so two files only ever reach
                  this comparison when they share both.
    8 seen        a release already seen to succeed for this show
    9 name        a stable last resort: the order never depends on input order

⚠ Rank, then escalate. This picks who goes first; the timing verdict decides who wins.
"""
import functools

from hato import config, formats, tokens
from hato.credentials import OPENSUBTITLES
from hato.episodes import QUALITIES

#: The order with `.ass` preferred -- 1.0.2's, and `rank()`'s default.
FORMAT_ORDER = formats.order(formats.DEFAULT_PREFERENCE)
#: ⚠ "unknown" sits between: 60 of entry 11446's 120 files carry no language tag
#: at all (NanakoRaws, shincaps -- broadcast captions), and on jimaku an untagged
#: file is far likelier Japanese-only than one tagged with a second language.
LANGUAGE_ORDER = ("single-ja", "unknown", "multi")
#: ⭐ LAYER 20 -- a CHINESE run's order (`tokens.chinese_class`): ⭐ SIMPLIFIED FIRST, so a
#: season pack holding `.chs` and `.cht` gives every episode in one script (by size alone
#: the two would alternate), then traditional, then a Chinese file naming no script, then
#: untagged, then Chinese with a second language or script. `non-zh` is filtered out.
LANGUAGE_ORDER_ZH = ("simplified", "traditional", "chinese", "unknown", "multi")

#: 🚨 ONE NAME PER KEY PART, IN KEY ORDER. `_why` finds the first part where two
#: candidates differ BY POSITION, so a key element added without a name here does
#: not merely go unexplained -- every sentence after it describes the wrong part,
#: and the last one raises `IndexError`. Measured 2026-09-17 when `known` was
#: inserted: four checks went red reading *".ass is tried before .ass"* and
#: *"version 1 is tried before version 1"*. `rank()` now asserts the two agree.
_KEY_PARTS = ("known", "format", "favourite", "source", "language", "fit", "coverage", "agreement",
              "version", "size", "seen", "name")

_LANGUAGE_WORDS = {"single-ja": u"Japanese-only", "unknown": u"untagged",
                   "multi": u"Japanese + another", "non-ja": u"not Japanese"}
_LANGUAGE_WORDS_ZH = {"simplified": u"simplified Chinese", "traditional": u"traditional Chinese",
                      "chinese": u"Chinese", "unknown": u"untagged",
                      "multi": u"Chinese + another", "non-zh": u"not Chinese"}
_FIT_WORDS = {"range": u"whole-range", "overlap": u"partial", "literal": u"literal-number",
              "guess": u"unbroken-tie guess", "position": u"by-position guess",
              "movie": u"movie"}
# 🚨 EVERY quality needs a word here, and a missing one is not a cosmetic fault: it
# is a `KeyError` from inside `_why`, which runs on the ordinary --explain path.
# Measured 2026-09-17 -- `position` was added to QUALITIES, this table was not, and
# the whole run died on a real folder. The check that now guards it is in
# `test_rank.py`; prose did not, because both halves read as complete on their own.
assert set(_FIT_WORDS) == set(QUALITIES), sorted(set(QUALITIES) ^ set(_FIT_WORDS))


class Ranked(object):
    """One candidate in its place."""

    __slots__ = ("candidate", "key", "reasons")

    def __init__(self, candidate, key):
        self.candidate = candidate
        self.key = key          # the sort tuple, parts in _KEY_PARTS order
        self.reasons = []       # sentences: why here

    def __repr__(self):
        return "Ranked(%r, %r)" % (self.candidate.name[:48], self.key[:6])


class Ranking(object):
    """`ordered` best first; `excluded` [(Candidate, reason)] in input order;
    `other_format` the excluded ones whose only fault was their FORMAT (9a)."""

    __slots__ = ("ordered", "excluded", "other_format", "chinese")

    def __init__(self, chinese=False):
        self.ordered = []
        self.excluded = []
        self.other_format = []
        self.chinese = chinese          # ⭐ LAYER 20 -- which language classes it ranked by


@functools.lru_cache(maxsize=8192)
def _facts(name, chinese=False):
    """Every token fact ranking needs, computed once per distinct name (Rule 4).
    ⭐ LAYER 20 -- `chinese`: the language class is a Chinese run's."""
    return (tokens.subtitle_format(name),
            tokens.chinese_class(name) if chinese else tokens.language_class(name),
            tokens.version(name), tokens.is_ai(name))


def _format_rank(fmt, order=FORMAT_ORDER):
    """⚠ THE TAIL BUCKET CARRIES ITS EXTENSION. `.vtt` and `.sup` are both
    "everything else", and returning one number for both made them EQUAL on
    part 1 -- so two different formats fell through to part 7 and were ordered
    by SIZE, which part 7's own printed reason says never happens. Measured
    2026-09-17; the capture holds only `.ass` and `.srt`, so no check on it
    could ever have seen it. The extension is a stable, meaningless tie-break
    -- exactly what a bucket with no ruled order should have."""
    if fmt in order:
        return (order.index(fmt), u"")
    return (len(order), fmt or u"")


def _language_rank(language, order=LANGUAGE_ORDER):
    """⚠ A class outside the order sorts after it rather than raising: the filter
    above is what keeps `non-ja` out, and it must be the ONLY thing that does --
    a crash here would hide a missing filter behind a traceback."""
    return order.index(language) if language in order else len(order)


def rank(candidates, *, allow_ai=False, seen_groups=frozenset(),
         prefer=formats.DEFAULT_PREFERENCE, fallback=True, favourites=(), lang=u"ja"):
    """-> Ranking. `candidates`: hato.episodes.Candidate for ONE video.

    `prefer` / `fallback` -- the person's format settings (9a). ⚠ The defaults
    here are 1.0.2's behaviour, every format ranked and none dropped; the RUN
    passes `config.toml`'s, whose fallback default is OFF.
    `favourites` -- release group names, first tried first (16k). ⚠ Empty here
    (1.0.9's order); the RUN passes `config.toml`'s, whose default is NanakoRaws.
    `lang` -- ⭐ LAYER 20: a CHINESE run ranks by Chinese classes and drops `non-zh`.
    """
    chinese = config.is_chinese(lang)
    ranking = Ranking(chinese)
    languages = LANGUAGE_ORDER_ZH if chinese else LANGUAGE_ORDER
    seen_names = set()
    kept = []
    order = formats.order(prefer)
    places = _favourite_places(favourites)
    for cand in candidates:
        name = cand.file["name"]
        fmt, language, version, ai = _facts(name, chinese)
        if ai and not allow_ai:
            ranking.excluded.append((cand, u"AI-generated -- the name carries a machine-transcription "
                                           u"marker. Whisper output has plausible timing and hallucinated "
                                           u"text; excluded unless --allow-ai, whatever its format."))
            continue
        if language == "non-ja":
            ranking.excluded.append((cand, u"Tagged with another language and no Japanese -- timing cannot "
                                           u"tell a Chinese subtitle from a Japanese one, so it is never "
                                           u"tried."))
            continue
        if language == "non-zh":
            ranking.excluded.append((cand, u"Tagged with another language and no Chinese -- a "
                                           u"Chinese run never tries it."))
            continue
        if name in seen_names:
            ranking.excluded.append((cand, u"A duplicate: the same file is already a candidate."))
            continue
        seen_names.add(name)
        if not formats.accepts(fmt, prefer, fallback):
            # ⭐ 9a -- AFTER the filters above, so a file that is AI or foreign is
            # never counted as "only in the other format": it would not have
            # been taken in any format.
            ranking.excluded.append((cand, u"Not .%s -- you prefer .%s, and \"%s\" is off "
                                           u"in Settings." % (prefer, prefer,
                                                              formats.fallback_words(prefer))))
            ranking.other_format.append(cand)
            continue
        size = cand.file.get("size")
        key = (# 🚨 A GUESS NEVER OUTRANKS A KNOWN NUMBER, whatever its format.
               # MEASURED 2026-09-17, the moment `position` landed: a by-position
               # guess in `.ass` ranked #1 over files whose OWN number read 3,
               # because format sorted before fit. ⭐ Sonic's ruling -- *".ass above
               # all else, even if it has chinese"* -- was about choosing between
               # candidates for the SAME episode, and it still decides every one of
               # those below. It was never about preferring a guessed episode to a
               # known one: which episode a file IS outranks what format it is in.
               1 if cand.quality in ("guess", "position") else 0,
               _format_rank(fmt, order),
               # ⭐ 16k -- a favourite group's file, after the format, before the language
               places.get(_group_key(name), len(places)),
               # ⭐ LAYER 20 -- a Chinese run lists assrt.net's AND OpenSubtitles' files: for
               # the same video assrt.net's is tried first, as it always was -- every
               # OpenSubtitles try spends one of its five downloads a day. 0 on jimaku.
               1 if cand.file.get("source") == OPENSUBTITLES else 0,
               _language_rank(language, languages),
               QUALITIES.index(cand.quality),
               # ⚠ Coverage says how clean a PARTIAL fit is. ⛔ NOT for a `range`
               # fit: one covers the whole folder by definition, and its coverage is
               # the share of the RELEASE that landed -- so comparing it would try a
               # 2-file release that happens to match your folder's length before a
               # complete one that covers every video at its own numbers. A literal
               # match against one video is always 1/(release size) for the same
               # reason.
               -round(cand.coverage, 6) if cand.quality in ("overlap", "guess") else 0,
               # ⭐ THE NUMBER BOTH SIDES ALREADY NAME, before a re-numbered one.
               0 if cand.offset in (None, 0) else 1,
               -version,
               -(size if isinstance(size, int) else 0),
               0 if cand.group in seen_groups else 1,
               name)
        # ⭐ THE CHECK THAT REPLACES REMEMBERING. `_why` reads the key BY POSITION
        # against `_KEY_PARTS`; one added without the other explains the wrong part
        # and eventually raises. Measured 2026-09-17 -- this is cheaper than the four
        # red checks that found it, and it fires on the first ranked candidate.
        assert len(key) == len(_KEY_PARTS), (len(key), len(_KEY_PARTS), _KEY_PARTS)
        kept.append(Ranked(cand, key))
    kept.sort(key=lambda r: r.key)
    for i, r in enumerate(kept):
        fmt, language, version, ai = _facts(r.candidate.file["name"], chinese)
        if ai:
            r.reasons.append(u"AI-generated, and allowed by --allow-ai.")
        if i > 0:
            r.reasons.append(u"Below #%d: %s" % (i, _why(kept[i - 1], r, prefer, len(places),
                                                         chinese)))
        if i + 1 < len(kept):
            r.reasons.append(u"Above #%d: %s" % (i + 2, _why(r, kept[i + 1], prefer, len(places),
                                                             chinese)))
        if len(kept) == 1:
            r.reasons.append(u"The only candidate.")
    ranking.ordered = kept
    return ranking


def _group_key(name):
    u"""The release group a file name opens with, folded -- Layer 15's *same provider*
    rule, ONE copy (`untimed.provider`). -> str or None."""
    from hato import untimed
    return untimed.provider(name)


def _favourite_places(favourites):
    u"""[names] -> {folded group: its place}, the first named first."""
    places = {}
    for name in favourites or ():
        key = _group_key(u"[%s]" % (u"%s" % name).strip().strip(u"[]").strip())
        if key and key not in places:
            places[key] = len(places)
    return places


def _why(upper, lower, prefer=formats.DEFAULT_PREFERENCE, favourites=0, chinese=False):
    """The sentence for the FIRST key part where `upper` beats `lower`."""
    part = next((i for i, (a, b) in enumerate(zip(upper.key, lower.key)) if a != b), len(_KEY_PARTS) - 1)
    uc, lc = upper.candidate, lower.candidate
    ufmt, ulang, uver, _ = _facts(uc.file["name"], chinese)
    lfmt, llang, lver, _ = _facts(lc.file["name"], chinese)
    words = _LANGUAGE_WORDS_ZH if chinese else _LANGUAGE_WORDS
    what = _KEY_PARTS[part]
    if what == "known":
        return (u"its number is known, not guessed -- a file whose own numbering places it "
                u"is tried before a %s, whatever format either is in."
                % _FIT_WORDS[lc.quality])
    if what == "format":
        if ufmt not in FORMAT_ORDER and lfmt not in FORMAT_ORDER:
            return (u".%s is tried before .%s -- neither is .ass, .ssa or .srt, so nothing "
                    u"ranks them and the extension decides. ⛔ Never their size." % (ufmt, lfmt))
        if prefer != formats.DEFAULT_PREFERENCE:
            return u".%s is tried before .%s -- you prefer .%s (Settings)." % (ufmt, lfmt, prefer)
        return u".%s is tried before .%s (RULED 2026-09-17: .ass above every other format)." % (ufmt, lfmt)
    if what == "favourite":
        from hato import untimed
        mine = untimed.provider_shown(uc.file["name"])
        if lower.key[2] >= favourites:
            return u"[%s] is a favourite group, tried first." % mine
        return u"[%s] comes before [%s] in your favourite groups." % (
            mine, untimed.provider_shown(lc.file["name"]))
    if what == "source":
        return (u"assrt.net's file is tried before OpenSubtitles' -- OpenSubtitles allows "
                u"five downloads a day.")
    if what == "language":
        return u"%s is tried before %s, within .%s." % (words[ulang], words[llang], ufmt)
    if what == "fit":
        return u"a %s fit is tried before a %s fit." % (_FIT_WORDS[uc.quality], _FIT_WORDS[lc.quality])
    if what == "coverage":
        return u"more of its release fitted (%d%% against %d%%)." % (
            round(uc.coverage * 100), round(lc.coverage * 100))
    if what == "agreement":
        return (u"both sides already name the same episode -- a file placed at its own number "
                u"is tried before one re-numbered by %s." % _offset_words(lc.offset))
    if what == "version":
        return u"release version %d is tried before version %d." % (uver, lver)
    if what == "size":
        return (u"bigger (%s B against %s B) -- size is only ever compared between .%s %s files."
                % (_bytes(uc), _bytes(lc), ufmt, words[ulang]))
    if what == "seen":
        return u"its release (%s) has already succeeded for this show." % uc.group
    return u"nothing else separates them, so the name decides and the order is stable."


def _offset_words(offset):
    return u"nothing" if offset in (None, 0) else u"%+d" % offset


def _bytes(cand):
    size = cand.file.get("size")
    return u"{:,}".format(size) if isinstance(size, int) else u"?"


# ---------------------------------------------------------------------------
# explain
# ---------------------------------------------------------------------------

def _stated_words(who):
    u"""LAYER 16: the line under a candidate whose offset was STATED, not fitted."""
    from hato.episodes import STATED_BY
    return u"Its offset is stated by %s (the Frieren fix v2), not fitted." % STATED_BY.get(who, who)


def explain(ranking):
    """The `hato rank --explain` rendering: every candidate with its key and the
    reason for its place, then everything the filters removed and why."""
    out = [u"%d candidate%s ranked · %d excluded" % (
        len(ranking.ordered), u"" if len(ranking.ordered) == 1 else u"s", len(ranking.excluded))]
    rows = [(u"#", u"format", u"language", u"fit", u"v", u"size B", u"release", u"file")]
    chinese = getattr(ranking, "chinese", False)
    words = _LANGUAGE_WORDS_ZH if chinese else _LANGUAGE_WORDS
    for i, r in enumerate(ranking.ordered):
        c = r.candidate
        fmt, language, version, _ai = _facts(c.file["name"], chinese)
        rows.append((u"%d" % (i + 1), u".%s" % fmt if fmt else u"(none)", words[language],
                     u"%s %d%%" % (c.quality, round(c.coverage * 100)), u"%d" % version, _bytes(c),
                     c.group, c.file["name"]))
    widths = [max(len(row[k]) for row in rows) for k in range(7)]
    right = (0, 4, 5)
    for i, row in enumerate(rows):
        cells = [row[k].rjust(widths[k]) if k in right else row[k].ljust(widths[k]) for k in range(7)]
        out.append(u"  " + u"  ".join(cells) + u"  " + row[7])
        if i:
            stated = getattr(ranking.ordered[i - 1].candidate, "stated", None)
            if stated:
                out.append(u"  " + u" " * (widths[0] + 2) + _stated_words(stated))
            for reason in ranking.ordered[i - 1].reasons:
                out.append(u"  " + u" " * (widths[0] + 2) + reason)
    if ranking.excluded:
        out.append(u"")
        out.append(u"EXCLUDED")
        for cand, reason in ranking.excluded:
            out.append(u"  %s" % cand.file["name"])
            out.append(u"      %s" % reason)
    return u"\n".join(out)
