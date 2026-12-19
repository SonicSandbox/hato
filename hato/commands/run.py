# -*- coding: utf-8 -*-
u"""The folder run -- walk, skip, fetch, sync, name, keep. The front door.

    hato <folder> [<folder> ...] [flags]
    hato                                  every folder in config.toml

⭐ THIS IS THE WHOLE JOB (`spec/05-interface.md`). The user never runs two
tools: `pipeline.run()` decides, `hato/report.py` renders, and this module is
what joins them to the real client, the real state DB and the run lock.

===========================================================================
⚠ THE RUN LOCK IS HERE AND NOWHERE ELSE
===========================================================================

`pipeline.run()` deliberately takes none -- a library caller may already hold
one (`hato/pipeline.py`). So the CLI takes it, and a second process **exits
cleanly with a message rather than racing** (`06-edge-cases.md` §9).

🚨 AND IT EXITS 0. `10-deployment.md` says the second process *"exits cleanly"*
and also that non-zero means *"it could not run at all"*, and those two readings
disagree on this one case. Built as 0, because the overlap the spec names --
*"a scheduled run overlaps a manual one"* -- is a NORMAL consequence of
scheduling, and a nightly task that goes red every time somebody runs hato by
hand is a false alarm that trains its owner to ignore real ones. The message
says plainly that nothing ran. Recorded in `spec/05-interface.md` for Sonic.

===========================================================================
⭐ THE LOG IS WRITTEN HERE, NOT BY THE `.cmd`
===========================================================================

`05-interface.md`: *there is exactly one config, not three* -- so the launcher
must not parse `config.toml` to find `log.path`, and a batch file cannot rotate
by runs anyway. Every run appends its full PLAIN render under a dated banner and
then trims the file to `log.keep` runs, temp-plus-rename (`LEDGER-HOT.md`).
⛔ A log that cannot be written is a NOTE on the run, never the run's failure.

===========================================================================
⛔ EXIT CODES -- A REFUSAL IS NOT A FAILURE
===========================================================================

    0   it ran. ⛔ Refusals, NOT_FOUNDs, errors on individual videos and a
        lock held by another run are all normal outcomes and must never turn a
        scheduled task red (`10-deployment.md` rule 4)
    1   it could not run: bad config, no key, no readable folder, a crash
    2   usage

⚠ A run that STOPPED early (a 401, an unreachable server) is exit 1: the run was
cut short and the remaining videos were never looked at, which is the one
in-run condition a person must be told about by a red task.
"""
from __future__ import print_function

import json
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

from hato import config as config_module, credentials, lastrun, paths, pipeline, \
    present, report, retries
from hato.cache import Cache
from hato.client import JimakuClient, NoRecording, RecordedSession
from hato.kitsu import KitsuClient
from hato.resolution import ResolutionCache
from hato.runlock import LockHeld, LockUnusable, RunLock
from hato.state import StateDB

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

#: How long `--wait` keeps trying for a lock another run holds, and how often.
#: ⚠ Longer than any run a person starts; a first run over a large library is
#: the longest there is.
LOCK_WAIT_SECONDS = 3 * 3600
LOCK_POLL_SECONDS = 2.0

#: Recorded responses were made with a real key and check none (`hato identify`).
STAND_IN_KEY = u"recorded-responses-need-no-key"

#: The banner every run's log block opens with -- and the rotation marker.
LOG_BANNER = u"=== hato %s ==="
_BANNER_HEAD = u"=== hato "


def register(parser):
    parser.add_argument("folders", nargs="*", metavar="FOLDER",
                        help="folders to scan. With none, config.toml's `folders` are used")
    parser.add_argument("--dry-run", action="store_true",
                        help="identify and plan; download nothing, write nothing")
    parser.add_argument("--json", action="store_true",
                        help="NDJSON, one object per video, then one for the run")
    # ⭐ RUNBOOK 7b. ⛔ OPT-IN, so without it the output is byte-identical to
    # what every existing consumer already reads. The window needs it because
    # every object `--json` emits is built from a FINISHED report -- see the
    # `_progress_emitter` note below.
    parser.add_argument("--progress", action="store_true",
                        help="with --json, also emit {\"type\": \"progress\"} lines "
                             "AS THE RUN HAPPENS, before the per-video objects")
    parser.add_argument("--verbose", action="store_true",
                        help="raw multiples and per-candidate scores as well")
    parser.add_argument("--quiet", action="store_true",
                        help="print nothing; the log is the record (what the scheduler uses)")
    parser.add_argument("--force", action="store_true",
                        help="ignore the state DB -- re-try refusals, re-query negatives. "
                             "⛔ Never overrides a blacklist")
    # ⭐ RUNBOOK 8e -- the window's *Look again now* (D3). Narrower than --force on
    # purpose: it skips the WAIT, and a file already refused for the video is
    # still never downloaded again.
    parser.add_argument("--retry-now", action="store_true",
                        help="look again now at a video hato is waiting to retry -- a "
                             "file already refused is still never downloaded again")
    parser.add_argument("--only", action="append", metavar="VIDEO",
                        help="work on just this video, inside the folders given "
                             "(repeatable). Such a run leaves the window's memory of "
                             "the last full run alone")
    # ⭐ ADVERSARY 2026-09-22 A33 -- the window's *Look again now* over a few
    # hundred waiting episodes was a command line Windows refused to start.
    parser.add_argument("--only-list", metavar="FILE",
                        help="like --only, for every video named in FILE, one per line")
    # ⭐ ADVERSARY 2026-09-22 L1 -- how the TRAY starts every run. It asks whether
    # a run holds the lock and then spawns; a run starting in the second or two
    # before this child reaches the lock made it exit with nothing scanned.
    parser.add_argument("--wait", action="store_true",
                        help="if another hato run holds the lock, wait for it to finish "
                             "(up to %d hours) instead of exiting" % (LOCK_WAIT_SECONDS // 3600))
    parser.add_argument("--candidates", type=int, metavar="N",
                        help="how many candidates to try before refusing (default 3)")
    parser.add_argument("--out", metavar="DIR",
                        help="write there instead of beside the video, mirroring the source tree")
    parser.add_argument("--subs-dir", metavar="DIR",
                        help="where the kept originals go. ⛔ Refused inside a scanned folder")
    parser.add_argument("--lang", metavar="CODE", help="default ja")
    parser.add_argument("--no-recurse", action="store_true", help="do not walk subfolders")
    # ⭐ OPT-IN since 2026-09-17 (Sonic): *"there may be bad files downloaded in the
    # zip"*. Unpacking a stranger's archive is the one place hato acts on structure it
    # did not author, so the default is OFF and the flag turns it on for one run.
    parser.add_argument("--archives", action="store_true",
                        help="open archive candidates (.zip/.7z/.rar). Default: off")
    # ⭐ Sonic, 2026-09-17: *"if they have it toggled, it will find another one even if
    # there already is a japanese track on it"* -- for a poor embedded track (an SDH
    # rip) when a fansub file is wanted instead. ⚠ Not wasteful: that embedded track
    # becomes the reference the download is timed against.
    # ⚠ 14c: and it DOWNLOADS -- even when config.toml says to save the ones inside.
    parser.add_argument("--even-if-embedded", action="store_true",
                        help="fetch even for a video that already carries a Japanese "
                             "track -- even when config.toml says to save it beside the "
                             "video. Default: such videos are skipped for free")
    # ⭐ LAYER 15 (signed off 2026-09-26) -- a video with NO subtitle track, for ONE run:
    # skipped (`off`), or a subtitle picked by its NAME, placed NOT TIMED. As --archives,
    # the file's setting stands unless this names another. ⛔ Never a default of its own.
    parser.add_argument("--untimed", choices=("off", "same_provider", "any_provider"),
                        help="a video with no subtitle track: off (skip it), same_provider "
                             "or any_provider -- a subtitle picked by its name, placed NOT "
                             "TIMED as <video>.jpn.<ext>. Default: config.toml's `untimed`, "
                             "which is off")
    parser.add_argument("--allow-ai", action="store_true",
                        help="allow machine-generated subtitles as candidates")
    parser.add_argument("--no-color", action="store_true",
                        help="never colour, even on a terminal")
    parser.add_argument("--no-log", action="store_true", help="do not write the run log")
    parser.add_argument("--fixtures", metavar="DIR",
                        help="answer every jimaku request from recorded responses under DIR "
                             "instead of the network (no key is read)")


# ---------------------------------------------------------------------------
# ⭐ the one place the run's world is built -- and the suite's seam
# ---------------------------------------------------------------------------

class World(object):
    u"""Everything `pipeline.run()` is handed, plus the things to close.

    ⛔ A SEAM, and a deliberate one. `test_endtoend.py` must drive the REAL
    `cli.main()` -- argument parsing, the lock, the log, the renderer, the exit
    code -- while supplying subtitle bytes and a verdict, because Whitelist 2
    forbids recording a subtitle BODY and the download fixtures are metadata
    only (`07-test-plan.md`). Replacing `build_world` is how it does that, so
    everything else on the path is the product.
    """

    __slots__ = ("client", "db", "resolutions", "kitsu", "cache",
                 "downloader", "engine", "reader", "extractor")

    def __init__(self, client, db, resolutions, kitsu=None, cache=None,
                 downloader=None, engine=None, reader=None, extractor=None):
        self.client = client
        self.db = db
        self.resolutions = resolutions
        self.kitsu = kitsu
        self.cache = cache
        self.downloader = downloader
        self.engine = engine
        self.reader = reader
        self.extractor = extractor              # ⭐ 14c

    def close(self):
        for owned in (self.db,):
            try:
                owned.close()
            except Exception:                     # ⚠ never the reason a run fails
                pass


def build_world(args, lang=u"ja"):
    u"""-> World. Raises `credentials.KeyMissing` / `paths.PathError` by name.

    ⭐ LAYER 20 -- a CHINESE run (`config.is_chinese`) gets the Chinese client: assrt.net
    and OpenSubtitles, on the learner's own keys, with Kitsu's other names for a title
    that finds nothing (the client's own; the world's `kitsu` stays None). ⛔ It reads no
    jimaku key, and a Japanese run builds none of it."""
    fixtures = Path(args.fixtures).expanduser() if args.fixtures else None
    session = RecordedSession(fixtures) if fixtures is not None else None
    if config_module.is_chinese(lang):
        from hato import chinese
        if fixtures is not None:
            client = chinese.ChineseClient(
                assrt=credentials.Key(STAND_IN_KEY, u"--fixtures", credentials.ASSRT),
                opensubtitles=credentials.Key(STAND_IN_KEY, u"--fixtures",
                                              credentials.OPENSUBTITLES),
                session=session, kitsu=KitsuClient(session))
        else:
            client = chinese.build(kitsu=KitsuClient(session))
        return World(client=client, db=StateDB(), resolutions=ResolutionCache(),
                     kitsu=None, cache=Cache())
    if fixtures is not None:
        key = credentials.Key(STAND_IN_KEY, u"--fixtures")
    else:
        key = credentials.resolve_key()
    return World(client=JimakuClient(key, session),
                 db=StateDB(), resolutions=ResolutionCache(),
                 kitsu=KitsuClient(session), cache=Cache())


# ---------------------------------------------------------------------------
# the log
# ---------------------------------------------------------------------------

def _report_fault(args, cfg, run_report, plain, exc, logged=False):
    u"""A fault in the report AFTER a run that wrote files (#6). -> EXIT_FAILED

    ⛔ The files stay and `_remember` already ran -- nothing here undoes them. But a
    report that could not be shown is still a fault, so: ONE plain sentence on stderr
    (a traceback on screen reads as *"the run broke"*), and the traceback where the
    crash path puts its own -- this run's block in the log, with whatever of the
    report did render, so the run is not missing from the log. Never raises.
    ⛔ 16z Z-D4: ONE RUN, ONE BLOCK. `logged` -- the run's block is already in the log
    (the fault came after, e.g. stdout gone under `hato | more`): no second block, which
    `_trim` would count as a run. The sentence on stderr names the fault.
    """
    head = (u"the run finished, but its report could not be shown (%s: %s)"
            % (type(exc).__name__, exc))
    trace = traceback.format_exc()
    note = None
    if not args.no_log and not logged:
        crashes = u"\n".join(getattr(run_report, "crashes", None) or [])
        block = u"\n\n".join(part for part in (plain, crashes, u"hato: %s\n%s" % (head, trace))
                             if part)
        try:
            note = log_text(block, cfg.log_path_resolved, cfg.log_keep)
        except Exception as again:          # ⚠ the log WAS the fault: say so, never raise
            note = u"the run log could not be written (%s: %s), so this run is not in it." % (
                type(again).__name__, again)
    if args.no_log:
        tail = u"--no-log was given, so the details are not in hato.log"
    elif logged:
        tail = u"the run itself is in hato.log"
    elif note:
        tail = u"and the details could not be put in hato.log"
    else:
        tail = u"the details are in hato.log"
    sys.stderr.write(u"hato: %s -- %s.\n" % (head, tail))
    if note:
        sys.stderr.write(u"hato: %s\n" % note)
    return EXIT_FAILED


def log_text(text, path, keep):
    u"""Append one run's block and trim the file to `keep` runs. -> note or None

    ⚠ APPEND FIRST, TRIM SECOND. The append cannot lose anything (`open(...,'a')`
    never truncates); the trim rewrites, and a rewrite is temp-plus-rename or it
    is a way to lose a log to a `UnicodeEncodeError` halfway through
    (`LEDGER-HOT.md` -- it destroyed a spec file on 2026-09-07).
    """
    path = Path(path)
    block = u"%s\n%s\n" % (LOG_BANNER % datetime.now().strftime(u"%Y-%m-%d %H:%M:%S"),
                           report.strip_ansi(text).rstrip())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(str(path), "a", encoding="utf-8", newline="\n") as fh:
            fh.write(block + u"\n")
    except (OSError, UnicodeError) as exc:
        return u"the run log at %s could not be written (%s), so this run is not in it." % (
            path, exc)
    try:
        _trim(path, keep)
    except (OSError, UnicodeError) as exc:
        return u"the run log at %s could not be rotated (%s); it will keep growing." % (
            path, exc)
    return None


def _trim(path, keep):
    with open(str(path), encoding="utf-8") as fh:
        text = fh.read()
    blocks = text.split(_BANNER_HEAD)
    # `blocks[0]` is whatever preceded the first banner -- kept only if it has
    # content, so a hand-written note at the top of the log is not eaten.
    head = blocks[0]
    runs = [_BANNER_HEAD + b for b in blocks[1:]]
    if len(runs) <= max(int(keep), 1):
        return
    kept = head + u"".join(runs[-max(int(keep), 1):])
    temp = path.with_name(path.name + u".new")
    with open(str(temp), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(kept)
    os.replace(str(temp), str(path))


# ---------------------------------------------------------------------------
# the terminal
# ---------------------------------------------------------------------------

def wants_colour(args, stream=None):
    u"""⛔ COLOUR ONLY ON A REAL TERMINAL. ANSI in a log file is noise
    (`10-deployment.md` rule 3), and the scheduled run's output is a file."""
    if args.no_color or args.json or os.environ.get("NO_COLOR"):
        return False
    stream = sys.stdout if stream is None else stream
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


def terminal_width(stream=None):
    u"""The console's width when there is a console, else the fixed one -- so a
    log file is comparable between runs and between machines."""
    stream = sys.stdout if stream is None else stream
    try:
        if not stream.isatty():
            return report.DEFAULT_WIDTH
    except (AttributeError, ValueError):
        return report.DEFAULT_WIDTH
    try:
        import shutil
        columns = shutil.get_terminal_size((report.DEFAULT_WIDTH, 25)).columns - 1
    except Exception:
        return report.DEFAULT_WIDTH
    return max(report.MIN_WIDTH, min(columns, 120))


def _say(args, text):
    u"""Print to stdout -- unless nobody is reading it, or a MACHINE is.

    🚨 `--json` IS A STREAM WITH A GRAMMAR. `05-interface.md` §*The window*
    spawns `hato --json` and paints the NDJSON; one English sentence in that
    stream is a parse error, and the exit code beside it says the run succeeded.
    Gating on `args.quiet` alone let the lock-held sentence through -- measured
    2026-09-17. ⛔ Nothing reaches stdout in `--json` mode that is not NDJSON.
    """
    if args.quiet or getattr(args, "json", False):
        return
    sys.stdout.write(text if text.endswith(u"\n") else text + u"\n")
    sys.stdout.flush()


def _progress_emitter(args):
    u"""-> a `(dict) -> None` for `pipeline.run(on_progress=)`, or None.

    🚨 THE PART 1 DEFECT THIS CLOSES. `05-interface.md` §*The window* rules
    *"show the process as it does it automatically"*, and every object `--json`
    emits is built from a FINISHED `RunReport` -- `report.ndjson(run_report)`
    runs after `pipeline.run()` returns. So the window could paint a spinner
    and nothing else. The requirement had been checked against a command that
    emits the right objects at the wrong TIME.

    ⭐ OPT-IN, AND THE GRAMMAR IS UNTOUCHED. Without `--progress` this returns
    None, no branch in the pipeline runs, and stdout is byte-identical to the
    run before it. With it, the extra lines are NDJSON like everything else and
    carry `type` so a consumer filters rather than guesses -- which the suite
    already does (`test_json_is_ndjson_that_parses_one_object_per_video`).

    ⚠ A `result` line and the final `video` object describe the SAME video, on
    purpose: the live one is provisional and the final one is authoritative.
    Both go through `report.as_dict`, so they cannot drift into two shapes.

    ⛔ WITHOUT `--json` THERE IS NO STREAM TO PUT THEM IN. `--progress` alone
    would interleave JSON into the human render, so it is refused by
    `_check_progress` before the run starts rather than ignored here.
    """
    if not (args.progress and args.json and not args.quiet):
        return None

    def emit(event):
        result = event.pop("result", None)
        if result is not None:
            obj = report.as_dict(result)
            obj.update(event)
        else:
            obj = dict(event)
        obj["type"] = "progress"
        sys.stdout.write(
            json.dumps(obj, ensure_ascii=False, sort_keys=True) + u"\n")
        # ⛔ FLUSHED EVERY LINE. Unflushed, the pipe buffers ~8 KB and the whole
        # point -- that the line arrives WHILE the work happens -- is lost, in a
        # way no assertion about the finished output could ever see.
        sys.stdout.flush()

    return emit


def _fail(message):
    sys.stderr.write(u"hato: %s\n" % message)
    return EXIT_FAILED


def _usage_fail(message):
    u"""⚠ A FLAG GOT A VALUE IT MAY NOT HAVE -- exit 2, not 1.

    `10-deployment.md` rule 4 reads non-zero as *"it could not run at all"* and
    `hato/cli.py` splits that into 1 (it could not do what was asked) and 2
    (the asking was wrong). A mistyped flag is the second, and a person who ran
    `hato --candidates 0` wants to be told which word was wrong, not that hato
    is broken.
    """
    sys.stderr.write(u"hato: %s\n" % message)
    return EXIT_USAGE


def _retry_dues(db, cfg):
    u"""The dates the TRAY is to keep (RUNBOOK 8h). -> [datetime] or None.

    ⚠ THE CONFIGURED LANGUAGE, RESOLVED -- whatever this run was asked for. The
    tray runs `hato` over the configured folders in the configured language, so
    those are the only promises it can keep: a `--lang` one-off rewrote the file
    with its own language's dates and dropped every other (ADVERSARY 2026-09-22
    R3), and a config spelling `jpn` asked the DB for rows it keeps under `ja`,
    which emptied the file on every run (F1).

    ⛔ NONE FROM A DB IN MEMORY: it holds only this run's rows, so its dates would
    replace every promise on disk with this run's (F5).
    ⛔ NEVER FAILS A FINISHED RUN: the subtitles are already beside the videos,
    and a tray that misses one wake-up is recovered by the next arrival or the
    next time it starts. None means *do not touch the file* -- a failed read
    writing an EMPTY list would cancel every promise already on disk.
    """
    if not getattr(db, "persistent", True):
        return None
    try:
        return db.retry_dues(present.language(cfg.lang))
    except Exception:                         # noqa: BLE001
        return None


def _remember(args, run_report, db, cfg):
    u"""What a finished run leaves behind for the window and the tray.

    🚨 CALLED INSIDE THE RUN LOCK (ADVERSARY 2026-09-22 S1). Written after the
    release, a run that finished first could overwrite the NEXT run's newer
    answer with its own older one -- the window's memory of the last run, and
    the dates the tray keeps. ⛔ Never fails a run: each writer swallows its own
    failure, and the subtitles are already beside the videos.
    """
    # ⭐ EVERY RUN LEAVES A TRACE THE WINDOW CAN READ (RUNBOOK 7i), whoever
    # started it -- the tray, the scheduler, or a terminal. Until this existed
    # only the window wrote one, so a tray-triggered run did its job and the
    # open window showed nothing: *"it worked but the ui didn't update."*
    #
    # 🚨 EXCEPT A DRY RUN, WHICH IS NOT A RUN (RUNBOOK 8a). `--dry-run` promises
    # *"write nothing"*, and this wrote the window's memory: measured 2026-09-22,
    # the handoff's own diagnostic command replaced Sonic's last real run with 68
    # rows of *"would fetch"*, which the window paints as *"something went
    # wrong"*. The command a person runs to LOOK must not change what it shows.
    if args.dry_run:
        return
    # ⚠ NOR A RUN OVER --only VIDEOS (RUNBOOK 8e): *Look again now* on one row
    # would otherwise replace the whole library's snapshot with one row, and the
    # Subtitles tab would forget everything else. The window that asked is
    # reading this run's stream; nobody else is waiting on it.
    if not args.only:
        lastrun.save([report.as_dict(r) for r in run_report.results],
                     report.run_dict(run_report))
    # ⭐ RUNBOOK 8h -- AND WHEN IT PROMISED TO LOOK AGAIN, for the tray to keep.
    # ⚠ An `--only` run writes this one: it is read from the state DB, not from
    # the run's rows, so one row's look-again cannot shrink it.
    dues = _retry_dues(db, cfg)
    if dues is not None:
        retries.save(dues)


def check_only(settings):
    u"""An `--only` video no walk of this run could reach, refused. -> message|None

    ⛔ A VIDEO THE WALK WILL NOT FIND IS REFUSED, NOT RUN (ADVERSARY 2026-09-22
    F7). `--only` filters what the walk finds, so a real file outside every
    folder given -- or inside a skipped one, or in a subfolder of a run that
    does not look in subfolders -- is found by no walk, and the run exited 0
    having looked at nothing: the silent miss `check_flags` already refuses for
    a name that is not a file. ⚠ The walk's own rules, asked of the same
    functions (`paths.under_any`), never a second copy of them.
    """
    for video in settings.only:
        problem = unreachable(settings, video)
        if problem:
            return problem
    return None


def unreachable(settings, video, lead=None):
    u"""Why no walk of this run reaches `video` -- or None when one does. ⚠ The walk's
    own rules (`paths.under_any`), asked of one video: `check_only`'s, and the list's.
    `lead`: the sentence's start (`--only names <video>, which` by default)."""
    lead = (u"--only names %s, which" % video) if lead is None else lead
    roots = [f for f in settings.folders if paths.under_any(video, (f,))]
    if not roots:
        return (u"%s is not inside %s -- no run over %s would "
                u"look at it." % (lead, u" or ".join(settings.folders),
                                  u"that folder" if len(settings.folders) == 1
                                  else u"those folders"))
    if paths.under_any(video, settings.skip_folders):
        return (u"%s is inside a skipped folder -- no run "
                u"looks there." % lead)
    here = paths.normalised(os.path.dirname(video))
    if not settings.recurse and here not in [paths.normalised(r) for r in roots]:
        return (u"%s is in a subfolder, and this run does not "
                u"look in subfolders." % lead)
    return None


#: ⭐ LAYER 17 -- how a left-out listed video's row begins.
LEFT_OUT = u"hato did not look at it:"
#: ⭐ LAYER 17 -- while `--wait` waits for another run's lock under `--json --progress`,
#: one `progress` line this often: Surasura stops a run silent for 10 minutes (its P3).
LOCK_HEARTBEAT_SECONDS = 60.0


def split_listed(settings, named):
    u"""⭐ LAYER 17 -- an `--only-list` run's videos, split. -> (reachable, [(video, why)])

    🚨 A LIST IS A MACHINE'S, AND ONE NAME MUST NOT STOP THE OTHERS. Surasura's finder
    hands hato up to 200 waiting videos a run; refusing the whole list over ONE that is
    gone (a file deleted since Surasura looked), in a folder the person skips, or in a
    subfolder of a no-recurse config, failed every video beside it -- and Surasura then
    asks again an hour later, and fails again, for ever. ⭐ So each one no walk reaches
    is LEFT OUT, and still ANSWERED: an ERROR row of its own (`left_out_rows`), so the
    machine that listed it reads a `video` line for every name it gave -- a run with
    none reads as a run that failed whole (Surasura then waits an hour before asking
    about ANY folder). The rest run. ⛔ `--only` typed by a person still refuses,
    whole (`check_flags`, `check_only`): a typo there is told at once."""
    kept, left, seen = [], [], set()
    for video in named:
        key = os.path.normcase(video)
        if key in seen:
            continue                        # ⚠ one row a video, however often listed
        seen.add(key)
        if not os.path.isfile(video):
            left.append((video, u"%s it is not a file any more." % LEFT_OUT))
            continue
        problem = unreachable(settings, video, lead=u"%s it" % LEFT_OUT)
        if problem:
            left.append((video, problem))
        else:
            kept.append(video)
    return kept, left


def left_out_rows(left):
    u"""⭐ LAYER 17 -- one ERROR row per left-out listed video. -> [VideoResult]
    ⚠ ERROR, not a skip of a new kind: hato did not look at it, and nothing about a
    subtitle was decided -- no row is recorded, and the next list asks again."""
    from types import SimpleNamespace
    # 🚨 An object, never the bare path: `VideoResult` reads `.title`, and a `str` HAS one
    # -- the method -- which reached the JSON writer and failed the whole report.
    return [pipeline.VideoResult(SimpleNamespace(path=video, name=os.path.basename(video),
                                                 title=u"", season=None, episode=None),
                                 pipeline.ERROR, why) for video, why in left]


def _lock_sleep(args):
    u"""⭐ LAYER 17 -- `RunLock.acquire`'s sleep, saying so while `--wait` waits. -> fn

    🚨 A RUN WAITING FOR ANOTHER RUN IS NOT A HUNG RUN. Surasura's finder starts
    `--wait` runs and stops one that says nothing for 10 minutes -- so a list run
    queued behind the daily run was killed, read as failed, and every other folder
    waited an hour. Under `--json --progress` a `progress` line goes out at once and
    then every LOCK_HEARTBEAT_SECONDS (the window shows its `stage` as the live line).
    ⛔ Nothing without `--progress`: the stream's grammar is untouched."""
    import time
    emit = _progress_emitter(args)
    if emit is None:
        return time.sleep
    said = [None]

    def sleep(seconds):
        now = time.monotonic()
        if said[0] is None or now - said[0] >= LOCK_HEARTBEAT_SECONDS:
            said[0] = now
            emit({u"phase": u"waiting", u"stage": u"waiting for another hato run to finish"})
        time.sleep(seconds)

    return sleep


def check_flags(args):
    u"""Everything a FLAG can get wrong, refused before the run. -> message|None

    ===========================================================================
    🚨 THE FLAG AND THE FILE ARE TWO ROADS TO ONE SETTING, AND THEY DISAGREED
    ===========================================================================

    `config.toml` refuses `candidates = 0`, a relative `out`, a relative
    `subs_dir` and `lang = "ja-JP"`, each for a reason `05-interface.md` gives.
    The flags refused none of them, and every one of those reasons is about what
    the value DOES, not about where it was typed. Measured on 2026-09-17:

    * `--candidates 0` -> `fresh[:0]`, nothing tried, and the soft negative that
      records *it asked* written anyway. The corrected run reported *"asked for
      recently and not there yet"* and made ZERO API calls. One digit, one lost
      day. (`--candidates -1` is `fresh[:-1]` -- *all but the last*, silently.)
    * `--subs-dir kept` put the KEPT ORIGINALS -- which hato may never delete --
      into `<cwd>\\kept`. From Task Scheduler that is `%SystemRoot%\\System32`.
    * `--lang ja-JP` was accepted here and refused in the file, and `ja-JP` is
      the one tag `05-interface.md` names as broken on Jellyfin.

    ⛔ The sentences are `hato/config.py`'s own, called and never re-typed.
    """
    if args.candidates is not None and args.candidates < 1:
        return config_module.candidates_refusal(u"--candidates", args.candidates)
    for flag, value in ((u"--out", args.out), (u"--subs-dir", args.subs_dir)):
        # ⚠ The FOLDERS are deliberately not held to this: a person in a
        # terminal types `hato .`, and a scanned folder is read, never written.
        # These two are where hato PUTS things.
        if value and not os.path.isabs(os.path.expanduser(value)):
            return config_module.relative_path_refusal(flag, value)
    if args.lang is not None:
        try:
            config_module.check_lang(args.lang, u"--lang")
            # ⭐ AND TSUBASA'S ANSWER TOO, asked here rather than four frames
            # into the run: `jp` passes the naming rule and resolves to `und`,
            # and `und` matches every untagged subtitle in the library. Asking
            # now costs nothing and spends no key, no lock and no DB handle.
            present.language(args.lang)
        except (config_module.ConfigError, present.LanguageUnknown) as exc:
            return str(exc)
    # ⭐ RUNBOOK 7b. ⛔ REFUSED, NOT IGNORED. `--progress` writes JSON objects,
    # and without `--json` they would land in the middle of the human render --
    # so the flag would appear to work while corrupting the only output there
    # is. `--quiet` is the same question answered the other way: it means
    # nothing reaches stdout, and progress is stdout.
    if args.progress and not args.json:
        return (u"--progress emits JSON lines as the run happens, so it needs "
                u"--json to put them in. Use `--json --progress`.")
    if args.progress and args.quiet:
        return (u"--progress and --quiet contradict each other: --quiet means "
                u"nothing is printed, and progress is something printed.")
    for video in (args.only or ()):
        if getattr(args, "only_listed", None) and video in args.only_listed:
            continue                # ⭐ LAYER 17: a listed one is left out and said
        # ⛔ A NAME THAT MATCHES NOTHING IS REFUSED, NOT RUN. A run over the
        # folders that then found nothing to do would exit 0 having looked at
        # nothing -- the silent miss this flag exists to replace.
        if not os.path.isfile(os.path.abspath(os.path.expanduser(video))):
            return u"--only names %s, which is not a file." % video
    return None


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------

def read_only_list(args):
    u"""`--only-list FILE` folded into `args.only`. -> message|None

    ⚠ UTF-8, one video per line, blank lines ignored -- a Japanese path is the
    commonest line there is. A list that cannot be read is a usage mistake,
    refused before anything runs: running without it would look at every video.
    """
    source = getattr(args, "only_list", None)
    if not source:
        return None
    try:
        with open(os.path.expanduser(source), encoding="utf-8-sig") as handle:
            named = [line.strip() for line in handle if line.strip()]
    except (OSError, UnicodeDecodeError) as exc:
        return u"--only-list could not be read (%s: %s)." % (type(exc).__name__, exc)
    if not named:
        return u"--only-list names no video: %s" % source
    args.only = list(args.only or ()) + named
    args.only_listed = set(named)
    return None


def run(args):
    # ⭐ FIRST, AND BEFORE ANYTHING IS READ OR OPENED. A flag with a value it
    # may not have is wrong whatever config.toml says, and refusing it here
    # spends no key, no lock, no DB handle and no API call.
    problem = read_only_list(args) or check_flags(args)
    if problem:
        return _usage_fail(problem)

    try:
        cfg = config_module.load()
    except (config_module.ConfigError, paths.PathError) as exc:
        return _fail(str(exc))

    if not args.folders and not cfg.folders:
        # ⭐ Bare `hato` with nothing configured is the one case that is a USAGE
        # mistake rather than a run: the person has not told it what to do, and
        # the commands they were probably looking for are one screen away.
        from hato import cli
        sys.stderr.write(u"hato: no folder to scan -- none was given and `folders` is empty "
                         u"in %s.\n      Pass a folder, or add one to that file.\n\n"
                         % (cfg.path if cfg.path else u"config.toml"))
        sys.stderr.write(cli.usage() + u"\n")
        return EXIT_USAGE

    try:
        settings = pipeline.Settings.from_config(
            cfg,
            folders=[os.path.abspath(os.path.expanduser(f)) for f in args.folders] or None,
            lang=args.lang, out=args.out, subs_dir=args.subs_dir,
            candidates=args.candidates,
            archives=True if args.archives else None,
            skip_embedded=False if args.even_if_embedded else None,
            extract_embedded=False if args.even_if_embedded else None,
            allow_ai=True if args.allow_ai else None,
            recurse=False if args.no_recurse else None,
            untimed=args.untimed,
            force=args.force, dry_run=args.dry_run,
            retry_now=args.retry_now,
            only=[os.path.abspath(os.path.expanduser(v)) for v in (args.only or ())])
    except (pipeline.ConfigProblem, paths.PathError) as exc:
        # ⚠ `paths.PathError` TOO, AND THAT IS NOT DEFENSIVE. `cfg.subs_dir` is
        # a lazy property: with `subs_dir` empty it calls `paths.default_subs_dir()`
        # HERE, which is the first thing in a run to read HATO_CACHE. A relative
        # HATO_CACHE was therefore 22 lines of traceback while a relative
        # HATO_CONFIG -- caught above -- was one clean line. Measured 2026-09-17.
        return _fail(str(exc))
    # ⭐ LAYER 17 -- an `--only-list` run leaves out (and says) a video no walk reaches,
    # rather than refusing the list whole (`split_listed`); a typed `--only` still refuses.
    listed = set(os.path.abspath(os.path.expanduser(v))
                 for v in (getattr(args, "only_listed", None) or ()))
    left = []
    if listed:
        kept, left = split_listed(settings, [v for v in settings.only if v in listed])
        settings.only = tuple([v for v in settings.only if v not in listed] + kept)
    problem = check_only(settings)
    if problem:
        return _usage_fail(problem)
    if listed and not settings.only:
        # ⛔ NOTHING LEFT TO LOOK AT IS NOT "LOOK AT EVERYTHING": an empty `only` is no
        # filter at all, so the pipeline is never started -- each listed video's row
        # says why, then the `run` object.
        run_report = pipeline.RunReport(settings)
        run_report.results.extend(left_out_rows(left))
        return _finish(args, cfg, run_report)

    try:
        # ⭐ LAYER 20 -- the language is handed on only for a Chinese run: a Japanese one
        # calls the seam exactly as every hato before it (a suite's own one-argument stand-in)
        world = (build_world(args, settings.lang) if config_module.is_chinese(settings.lang)
                 else build_world(args))
    except (credentials.KeyMissing, paths.PathError) as exc:
        # 🚨 EXIT 2, NOT 1 -- AND A PERSON FOUND THIS THE HARD WAY.
        # Sonic, 2026-09-19, on the published 1.0.0: *"I gave it a new folder
        # to look at, and ran it, it doesn't do anything ... I THINK that
        # behavior happened because i didn't have the API key in."*
        #
        # ⛔ Exit 1 is *"it could not do what was asked"* and it is the NORMAL
        # code for a run where something needs a pick. So the window, which
        # treats only exit 2 as "could not run", read a keyless run as an
        # ordinary finished one and said **done** -- with nothing on screen
        # and the explanation on a stderr nobody was reading.
        #
        # ⭐ No key is *"the asking was wrong"* (`_usage_fail`): the setup is
        # incomplete, hato is not broken, and the two are different sentences.
        return _usage_fail(str(exc))
    except NoRecording as exc:
        # ⚠ Different thing: a recorded session was asked for and is not
        # there. That IS "could not do what was asked".
        return _fail(str(exc))
    except OSError as exc:
        return _fail(u"the run could not be set up: %s" % exc)

    lock = RunLock()
    try:
        try:
            lock.acquire(wait=LOCK_WAIT_SECONDS if args.wait else 0.0,
                         poll=LOCK_POLL_SECONDS, sleep=_lock_sleep(args))
        except LockHeld as exc:
            # ⛔ NOT a failure. See the module docstring -- exit 0, and say
            # plainly that nothing ran.
            # 🚨 AND NOT ON STDOUT UNDER `--json`. ⛔ ONE GATE, AND IT IS
            # `_say`'s: a second `if args.json` here would be a branch that
            # agrees with `_say` and hides it, so removing `_say`'s gate would
            # change nothing observable and no check could fail on it. `_say`
            # refuses the line; this puts it where a machine is not parsing.
            _say(args, u"hato: %s" % exc)
            if args.json:
                sys.stderr.write(u"hato: %s\n" % exc)
                # ⭐ RUNBOOK 8e. A machine reading `--json` got an EMPTY stdout and
                # exit 0 -- which the window read as a finished run and said
                # "done" over, while nothing had been looked at. It is told now,
                # in the grammar it reads: one typed NDJSON object.
                if not args.quiet:
                    sys.stdout.write(json.dumps(
                        {u"type": u"busy", u"reason": u"%s" % exc}, ensure_ascii=False)
                        + u"\n")
                    sys.stdout.flush()
            sys.stderr.write(u"hato: nothing was scanned and nothing was written.\n")
            return EXIT_OK
        except LockUnusable as exc:
            # ⚠ NOT another run -- the lock itself could not be created or read.
            # `hato/runlock.py` promises *"a message that says what to delete"*,
            # and a raw PermissionError through the scheduled path left the log
            # saying only *"hato exited 1"*. Measured 2026-09-17.
            return _fail(str(exc))
        try:
            run_report = pipeline.run(
                settings, client=world.client, db=world.db,
                resolutions=world.resolutions, kitsu=world.kitsu, cache=world.cache,
                downloader=world.downloader, engine=world.engine, reader=world.reader,
                extractor=world.extractor, on_progress=_progress_emitter(args))
            if lock.note:
                run_report.notes.append(lock.note)
            run_report.results.extend(left_out_rows(left))
            # ⭐ INSIDE the lock and before `world.close()`: the snapshot and the
            # dates are this run's, and no later run's answer is overwritten (S1).
            _remember(args, run_report, world.db, cfg)
        except pipeline.ConfigProblem as exc:
            return _fail(str(exc))
        except Exception as exc:                  # ⚠ a crash is a fault: say so, loudly
            crash = (u"hato: the run stopped on an unexpected %s: %s\n%s\n"
                     % (type(exc).__name__, exc, traceback.format_exc()))
            sys.stderr.write(crash)
            # 🚨 AND IN THE LOG -- this run's block IS the crash. 1.0.9's NoneType stop
            # left a tester's store holding `state.db` and nothing else: the return
            # came before `log_text`, so there was nothing to send (2026-10-04).
            if not args.no_log:
                note = log_text(crash, cfg.log_path_resolved, cfg.log_keep)
                if note:
                    sys.stderr.write(u"hato: %s\n" % note)
            return EXIT_FAILED
        finally:
            lock.release()
    finally:
        world.close()
    return _finish(args, cfg, run_report)


def _finish(args, cfg, run_report):
    u"""A finished run's report: logged once, then shown; its exit code."""
    # ⚠ #6 (2026-10-04 hunt): everything from here to `stopped` ran unguarded, so a fault
    # in the REPORT, after the run had written its files, left the screen a traceback and
    # the log nothing. ⭐ Every piece that can fail is built FIRST, then logged once, then
    # shown -- so a run is one block in the log whichever way it ends.
    plain, logged = None, False
    try:
        plain = report.render(run_report, colour=False, verbose=args.verbose,
                              width=report.DEFAULT_WIDTH)
        if args.json:
            lines = [] if args.quiet else list(report.ndjson(run_report))
        else:
            screen = report.render(run_report, colour=wants_colour(args),
                                   verbose=args.verbose, width=terminal_width())
        if not args.no_log:
            # ⭐ A show a fault in hato ended (`pipeline._Run._guarded`): its traceback goes
            # in this run's block -- the log's, never the screen's.
            crashes = u"\n".join(run_report.crashes)
            note = log_text(plain + (u"\n\n" + crashes if crashes else u""),
                            cfg.log_path_resolved, cfg.log_keep)
            logged = True               # ⛔ 16z Z-D4: whatever fails next, never a 2nd block
            if note:
                sys.stderr.write(u"hato: %s\n" % note)

        if args.json:
            if not args.quiet:
                for line in lines:
                    sys.stdout.write(line + u"\n")
                sys.stdout.flush()
        else:
            _say(args, screen)
    except Exception as exc:
        return _report_fault(args, cfg, run_report, plain, exc, logged)

    if run_report.stopped:
        # ⚠ The ONE in-run condition that is a failure: the run was cut short
        # and the videos after it were never looked at.
        sys.stderr.write(u"hato: the run stopped early: %s\n" % run_report.stopped)
        return EXIT_FAILED
    return EXIT_OK
