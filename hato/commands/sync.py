# -*- coding: utf-8 -*-
"""Sync ONE subtitle against ONE video through the port, and print what tsubasa said.

    hato sync <video> <subtitle> [--out DIR] [--dry-run]

This is RUNBOOK step 4a's Prove command, and it exists to show that the port returns
tsubasa's `Result` **unchanged** -- so it prints every public field the object carries,
enumerated at runtime rather than from a list here. A list would drift the moment
tsubasa adds a field, which is the drift the port exists to prevent.

⛔ It writes through tsubasa (`write=True`) unless --dry-run, exactly as the fetch loop
does. ⚠ The subtitle's name decides the output's language tag: an untagged name makes
tsubasa write `<video>.<ext>` with no tag at all (LEDGER-HOT), so pass the file under the
name hato would keep it as -- `<stem>.ja.srt`.

Exit 0 when the verdict is CONFIDENT, 1 when it is not, 2 for a usage mistake.

⭐ RUNBOOK 8e -- THIS IS ALSO THE WINDOW'S PICK, and it never worked. The window
spawned `hato sync <video> <subtitle> --json`, this command had no `--json`, and
every pick died on a usage error (exit 2) while the window -- which never read the
child -- painted it *"paired"* in green. Measured 2026-09-22.

    --json    one JSON object on stdout: what tsubasa said, and whether a file landed
    --force   ⭐ the PERSON overrides a timing refusal (tsubasa's own `force`: never
              an ERROR). Every candidate the window offers was already refused by
              this same deterministic check, so without it a pick cannot succeed.
              Exit 0 when the file was written, and the answer says it was FORCED.

⭐ HATO-SUBS Fix C (2026-12-09) -- A PICK WHOSE DOWNLOADED COPY IS GONE STILL WORKS.

    hato sync <video> --fetch <entry> <name> [--hash <sha256>] --json [--force]

downloads that file again from jimaku (one unmetered download, sent with no key, as a
run's are), checks it is the SAME file (`--hash`, the state DB's digest), keeps it in the
working cache and uses it. Sonic's *3-gatsu no Lion - 31*: a 77 % pick drawn dashed and
dead under *Click one to use it*, because its copy was no longer in the cache. Under
--json a file jimaku no longer has (`gone`: true) or has changed (`changed`: true) is
said in the answer, so the window can say so on the file's own row.

⭐ AND A FILE THAT LANDS IS HANDED TO SURASURA, as a run's is (the Layer 14 pass,
Z14-5; LAYER 16): copied into its library and registered when Surasura is installed,
`picked_by: person`, `verdict: forced` when the timing did not hold. A pick never was
copied once: the next run then skipped the video as present, so Surasura never had it.
"""
from __future__ import print_function

import json
import os
import sys

from hato import port

EXIT_OK = 0
EXIT_NOT_CONFIDENT = 1
EXIT_USAGE = 2

_VALUE_COLUMN = 22


def register(parser):
    parser.add_argument("video", help="the video file")
    parser.add_argument("subtitle", nargs="?",
                        help="the subtitle to retime against it (or --fetch one)")
    parser.add_argument("--fetch", nargs=2, metavar=("ENTRY", "NAME"),
                        help="download jimaku's file NAME on entry ENTRY again and use it -- "
                             "a pick whose downloaded copy is gone")
    parser.add_argument("--hash", metavar="SHA256",
                        help="with --fetch: the file must be this one, byte for byte")
    parser.add_argument("--out", metavar="DIR",
                        help="write the result into DIR instead of beside the video")
    parser.add_argument("--dry-run", action="store_true",
                        help="measure and report; write nothing")
    parser.add_argument("--force", action="store_true",
                        help="write it even if the timing does not hold -- YOUR call, "
                             "never hato's. Never overrides an ERROR")
    parser.add_argument("--json", action="store_true",
                        help="one JSON object: the verdict, and whether a file was written")


def _fields(result):
    """Every public, non-callable attribute on the Result, in name order.

    ⛔ Enumerated, never listed: `05-interface.md` promises tsubasa's Result is passed
    through *"verbatim ... every field, not a re-wrapped subset"*, and a hand-kept list
    here would quietly stop showing whatever tsubasa adds next.
    """
    out = []
    for name in sorted(dir(result)):
        if name.startswith("_"):
            continue
        try:
            value = getattr(result, name)
        except Exception as exc:                     # a property that raises is a FACT
            out.append((name, u"<raises %s: %s>" % (type(exc).__name__, exc)))
            continue
        if callable(value):
            continue
        out.append((name, value))
    return out


def _row(name, value):
    pad = max(_VALUE_COLUMN - len(name), 0)
    return u"  %s%s  %s" % (name, u" " * pad, value)


def answer(result, video, subtitle, forced_asked, dry_run):
    u"""The one object `--json` prints. -> dict

    ⭐ `written` is a FILE THAT LANDED, and `forced` says whose decision put it
    there. ⛔ Never `written` off the outcome alone: a dry run is CONFIDENT with
    no file, and a forced write is REFUSED with one (measured).
    """
    outcome, reason = port.outcome_and_reason(result)
    landed = bool(result.output_path) and os.path.isfile(result.output_path)
    return {u"type": u"pair", u"video": video, u"subtitle": subtitle,
            u"outcome": outcome, u"reason": reason or u"",
            u"written": landed and (port.wrote(result) or port.forced(result)),
            u"forced": bool(forced_asked) and landed and port.forced(result),
            u"output_path": result.output_path if landed else None,
            u"match_rate": getattr(result, u"match_rate", None),
            u"verdict_word": getattr(result, u"verdict_word", None),
            u"dry_run": bool(dry_run)}


def _refuse(args, message, code, **said):
    u"""A failure BEFORE a verdict. ⚠ Under --json it is still one object on
    stdout, so the window reads a sentence instead of an empty pipe. `said`: what
    the window reads besides the sentence (`gone`, `changed` -- Fix C)."""
    sys.stderr.write(u"hato sync: %s\n" % message)
    if getattr(args, "json", False):
        answer = {u"type": u"pair", u"written": False, u"forced": False,
                  u"outcome": u"ERROR", u"reason": message}
        answer.update(said)
        print(json.dumps(answer, ensure_ascii=False))
    return code


class FileChanged(Exception):
    u"""jimaku's file under that name is not the one that was tried (another hash)."""


def fetch_again(client, cache, entry, name, digest, lang):
    u"""⭐ Fix C -- the file a pick names, downloaded again. -> its path in the cache

    The cache first (a copy may be back: a later run tried it too), then ONE unmetered
    download through `client.download_url`'s guard. ⛔ `digest` given and the bytes
    differ: `FileChanged`, nothing kept -- a re-upload is another file, and a pick is of
    the one that was tried. ⛔ Never metered: no list is asked for, so a file jimaku
    removed is `DownloadNotFound`, said as gone."""
    from hato import cache as _cache
    from hato import client as _client
    from hato import keep
    stored = keep.download_name(name, lang)
    found = cache.find(digest, stored) if digest else None
    if found is not None:
        return str(found)
    data = client.download({"name": name, "url": _client.download_url(entry, name)})
    if digest and _cache.content_hash(data) != digest:
        raise FileChanged(u"jimaku's %s is not the file hato tried (it was uploaded again "
                          u"since), so it was not used" % name)
    return str(cache.store(data, stored))


def _fetched(args):
    u"""-> (path, None), or (None, exit code) after saying why (Fix C)."""
    from hato import cache as _cache
    from hato import client as _client
    from hato import config, credentials
    entry, name = args.fetch
    try:
        entry = int(entry)
    except ValueError:
        return None, _refuse(args, u"--fetch takes an entry number and a name, got %r" % entry,
                             EXIT_USAGE)
    try:
        lang = config.load().lang
    except config.ConfigError as exc:
        # ⛔ never a guessed language (s4 review): the copy's name carries it, and a
        # guess stores the file where the run's lookup never finds it
        return None, _refuse(args, u"hato's settings could not be read: %s" % exc, EXIT_USAGE)
    try:
        client = _client.JimakuClient(credentials.resolve_key())
        return fetch_again(client, _cache.Cache(), entry, name, args.hash, lang), None
    except _client.DownloadNotFound:
        return None, _refuse(args, u"jimaku no longer has %s" % name, EXIT_NOT_CONFIDENT,
                             gone=True)
    except FileChanged as exc:
        return None, _refuse(args, str(exc), EXIT_NOT_CONFIDENT, changed=True)
    except Exception as exc:                          # noqa: BLE001 -- said, never a crash
        return None, _refuse(args, u"%s could not be downloaded again: %s" % (name, exc),
                             EXIT_NOT_CONFIDENT)


def configured_out(video):
    u"""Where hato's own runs put `video`'s subtitle, when config sets `out`. -> dir or None

    🚨 ONE SOURCE OF TRUTH (ADVERSARY 2026-09-22 F12 / A25). With `out` set, a
    pick written BESIDE the video lands where no run and no `hato problems`
    looks: the row never settled, and the next run fetched again over the
    person's own choice. ⭐ `keep.target_dir`, asked with the configured folder
    the video sits under -- the question every run asks.

    ⚠ None -- beside the video, as before -- for a video under no configured
    folder, and for a config that will not load: a run there would not start
    either, and a pick is still worth writing.
    """
    from hato import config, keep, paths
    try:
        cfg = config.load()
    except Exception:                                 # noqa: BLE001 -- see the docstring
        return None
    if not cfg.out and cfg.write_beside_video:
        return None
    if not cfg.out:
        # ⭐ LAYER 17 -- `write_beside_video` off: hato's own folder, whatever the root
        return str(keep.own_dir(video))
    for folder in cfg.folders:
        if paths.under_any(video, (folder,)):
            try:
                return str(keep.target_dir(video, folder, cfg.out))
            except ValueError:
                return None
    return None


def hand_to_surasura(video, subtitle, written, forced, result=None):
    u"""⭐ LAYER 16 -- the pick handed to Surasura. -> (state or None, notes)

    ⚠ `configured_out`'s rule: a config that will not load hands nothing over -- a run
    there would not start either, and the pick itself still stands. ⛔ Never raises.
    """
    from hato import config, connect, state
    try:
        cfg = config.load()
    except Exception:                                 # noqa: BLE001 -- as above
        return None, []
    try:
        with state.StateDB() as db:
            # ⭐ LAYER 20 -- a Chinese pick goes to the Chinese library: the language the
            # timed file was written with, else this hato's own
            link = connect.refresh(cfg.surasura_connect, connect.handoff_lang(
                getattr(result, "lang", None) or cfg.lang))
            handoff = connect.Handoff(db, cfg.surasura_connect,
                                      subs_dir=str(cfg.subs_dir_resolved), link=link)
            verdict = connect.FORCED if forced else connect.TIMED
            got = handoff.keep(
                video=video, subtitle_path=written, verdict=verdict, picked_by=u"person",
                timing=connect.timing_of(result, verdict),
                series=connect.series_name(kept_path=subtitle,
                                           subs_dir=str(cfg.subs_dir_resolved), video=video),
                source_name=os.path.basename(subtitle))
            return got, handoff.notes
    except Exception as exc:                          # noqa: BLE001 -- a note, never an error
        return None, [u"Surasura was not handed the subtitle: %s" % exc]


def run(args):
    video = os.path.abspath(args.video)
    if bool(args.fetch) == bool(args.subtitle):
        return _refuse(args, u"give a subtitle, or --fetch ENTRY NAME -- one of the two",
                       EXIT_USAGE)
    if args.hash and not args.fetch:
        return _refuse(args, u"--hash goes with --fetch: a subtitle given by its path is "
                             u"used as it is", EXIT_USAGE)
    if args.fetch:
        if not os.path.isfile(video):
            return _refuse(args, u"the video is not a file: %s" % video, EXIT_USAGE)
        fetched, code = _fetched(args)
        if fetched is None:
            return code
        args.subtitle = fetched
    subtitle = os.path.abspath(args.subtitle)
    for path, what in ((video, "video"), (subtitle, "subtitle")):
        if not os.path.isfile(path):
            return _refuse(args, u"the %s is not a file: %s" % (what, path), EXIT_USAGE)

    out_dir = os.path.abspath(args.out) if args.out else configured_out(video)
    try:
        result = port.sync(video, subtitle, write=not args.dry_run, out_dir=out_dir,
                           force=args.force)
    except port.PortError as exc:
        return _refuse(args, str(exc), EXIT_NOT_CONFIDENT)
    except Exception as exc:                          # tsubasa's own refusals carry the fix
        return _refuse(args, u"%s: %s" % (type(exc).__name__, exc), EXIT_NOT_CONFIDENT)

    said = answer(result, video, subtitle, args.force, args.dry_run)
    said[u"surasura"] = None
    if said[u"written"]:
        # ⭐ Z14-5, LAYER 16 -- the run's own hand-off. ⛔ One that fails is NOT a
        # failed pick: the subtitle beside the video is written and correct.
        got, notes = hand_to_surasura(video, subtitle, said[u"output_path"], said[u"forced"],
                                      result)
        said[u"surasura"] = got
        if notes:
            said[u"surasura_error"] = u"; ".join(notes)
    if args.json:
        print(json.dumps(said, ensure_ascii=False, sort_keys=True))
        if said[u"written"]:
            return EXIT_OK
        return EXIT_OK if (args.dry_run and said[u"outcome"] == port.CONFIDENT) \
            else EXIT_NOT_CONFIDENT

    print(u"video        %s" % video)
    print(u"subtitle     %s" % subtitle)
    if args.dry_run:
        print(u"mode         --dry-run: measured, nothing written")
    print(u"")
    for name, value in _fields(result):
        print(_row(name, value))
    print(u"")

    outcome, reason = port.outcome_and_reason(result)
    print(u"outcome      %s" % outcome)
    if reason:
        print(u"reason       %s" % reason)
    if said[u"written"]:
        print(u"written      %s%s" % (result.output_path,
                                     u"  (by --force: the timing did not hold)"
                                     if said[u"forced"] else u""))
        if said[u"surasura"]:
            print(u"surasura     %s" % said[u"surasura"])
        elif said.get(u"surasura_error"):
            print(u"surasura     %s" % said[u"surasura_error"])
        return EXIT_OK
    # ⚠ Two shapes, never one sentence: a dry run nobody asked bytes of, and a write
    # that did not land. `03-permissions.md` §the read rule records the difference.
    print(u"written      nothing -- %s" % port.why_nothing_was_written(result))
    return EXIT_OK if outcome == port.CONFIDENT else EXIT_NOT_CONFIDENT
