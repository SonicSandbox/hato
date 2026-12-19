<p align="center">
  <img src="hato/data/hato-256.png" width="128" alt="hato">
</p>

<h1 align="center">hato&nbsp;&nbsp;鳩</h1>

<p align="center">
  <b>Japanese subtitles for your Japanese video.<br>
  Found, matched, and timed — without you doing anything.</b>
</p>

<p align="center">
  <sub>Point it at a folder. Leave it running. New episodes get their subtitles on their own.</sub>
</p>

---

## The short version

You have Japanese video. You want Japanese subtitles for it.

hato works out what each video **is**, finds the matching subtitle on
[jimaku.cc](https://jimaku.cc), and puts it next to the video under a name every
media player already loads.

Then it keeps doing it. Leave hato in your tray and the next episode you download
has its subtitle waiting for you.

<p align="center">
  <img src="gui-shots/01-subtitles.png" width="100%" alt="hato's main window, listing subtitles it fetched for several shows">
</p>

---

## What it actually does

**Works out what the video is.**
Not by folder names, not by `SxxExx`. It reads the filename the way a person does —
release group, season, episode, the romanised or Japanese title — and resolves it to
the right show.

**Finds the subtitle that goes with *your* copy.**
There are usually several. It picks by which release it came from and tries the next
one if the first does not fit.

**Times it to your exact file.** ⭐
This is the part nobody else does. A subtitle written for a different release is
seconds out — sometimes minutes, sometimes drifting scene by scene. hato hands it to
[tsubasa](https://pypi.org/project/tsubasa-sync/), which re-times it against your
video and **refuses to write anything it cannot verify**.

**Keeps watching.**
Turn it on and hato sits in the tray at about 13 MB. A new episode lands in a watched
folder, hato waits a minute for the download to finish, then goes and gets the
subtitle. You do nothing.

---

## No library required

No media server. No Sonarr, no Radarr, no Plex. No library renamed into a scheme
first.

**A folder is enough.**

---

## Get it

### Windows — the app

Download the zip from [Releases](https://github.com/SonicSandbox/hato/releases),
unzip it anywhere, and run **`hato.exe`**.

Nothing to install. Python is already inside it.

**From 1.0.4 on, hato keeps itself up to date.** A new version downloads and is
checked quietly; a small pill at the top says when it is ready, and it goes in when
you say — **Restart now**, or **When I close hato**. If only the tray is running, it
installs itself. If a new version cannot start, the one you had is put back.

### Any platform — from source

```bash
git clone https://github.com/SonicSandbox/hato
cd hato
pip install "tsubasa-sync[parsing]>=0.1.11" requests
```

Python 3.10 or newer. On 3.10 also `pip install "tomli>=1.1"` — 3.11 has it built in.

Run it from inside that folder:

```bash
python -m hato ~/Anime/Some\ Show      # the command line
python -m hato.gui                      # the window
python -m hato.watch                    # the tray watcher
```

**The window needs Qt**, which the line above does not install — it is about
70 MB and the command line does hato's whole job without it:

```bash
pip install "PyQt6>=6.5"
```

> ⚠ **hato is not installed onto your PATH by any of this.** It is a program
> you run from its own folder, not a package — so it is always
> `python -m hato`, never a bare `hato`. On Windows you can also drag a folder
> onto `hato-run.cmd`, or double-click `hato-gui.cmd` for the window.

### The key

jimaku's API needs a free key from your jimaku.cc account. In the app, open
**Settings → Jimaku key** and paste it — hato tests it there and tells you whether it
works.

From the command line:

```bash
python -m hato key --set-from /path/to/a/file-with-the-key
```

The file must be **plain text**. On a Mac, TextEdit saves rich text by default —
choose **Format → Make Plain Text** before saving, or skip the file and paste the
key straight in: `pbpaste | python -m hato key --set-from -`.

From the Windows download, the command line is `hato-cli.exe` — so
`hato-cli.exe key --set-from …`. (`hato.exe` is the **window**.)

It never goes in a config file, and hato never prints more than its last four
characters.

### Chinese subtitles

For a **Chinese** library — `lang = "zh"` in hato's config, or a Chinese library in
Surasura, which runs hato with `--lang zh` — hato looks somewhere else: **assrt.net
(射手网(伪))** and **OpenSubtitles**, both searched, with assrt.net's file tried first for
each video. Each needs your own free key; a Japanese library never asks for either and
never calls either. A later season is searched on assrt.net by name first (`<title> S02`).
When assrt.net finds nothing under the folder's title, Kitsu's other names for the show
(Chinese first, then English) are searched too — Kitsu needs no key.

- **assrt.net** — sign in at [assrt.net](https://assrt.net) and copy the API token
  from your user panel (用户面板). It answers 20 requests a minute; hato paces itself.
- **OpenSubtitles** — make a free account at opensubtitles.com, then *API consumers →
  New consumer*, and copy its API key. Without a logged-in account it gives **5
  downloads a day**; hato says so when they run out and the rest wait for the next run.

In the app they are in **Settings → Chinese subtitles** (the card shows only for a
Chinese library). From the command line, the same rules as jimaku's key:

```bash
python -m hato key --service assrt --set-from -          # paste the token, then Ctrl+Z / Ctrl+D
python -m hato key --service opensubtitles --set-from -
python -m hato key --service assrt --test                # one request: does it work?
```

Simplified Chinese is tried before traditional, files that name only another language
are never tried, and the timing still decides. Most Chinese subtitles are `.srt` (all of
OpenSubtitles' are): with the default `.ass` preference, tick *“or another format”* to
take them.

字幕服务由 [assrt.net](https://assrt.net) 提供 · subtitles also from
[OpenSubtitles](https://www.opensubtitles.com).

---

## When it isn't sure, it asks

hato will not guess. If two candidates both look plausible, or none of them times
cleanly, the episode goes to **Needs you** instead of being written badly.

<p align="center">
  <img src="gui-shots/frozen-04-needs-you.png" width="100%" alt="the Needs you tab: an episode hato could not decide on, with the subtitles it found to choose from">
</p>

---

## Set it and forget it

<p align="center">
  <img src="gui-shots/06-settings.png" width="100%" alt="hato's settings, showing the schedule, folder watching and start-with-Windows options">
</p>

| | |
| --- | --- |
| **Run every day** | A Windows scheduled task at a time you pick: hato starts, sweeps and exits. A day the computer sleeps through runs when it is next on |
| **Watch for new videos** | Sits in the tray and runs a minute after something appears |
| **Start with Windows** | hato is already watching when you sit down |
| **Subtitle format** | `.ass` or `.srt` first. The other kind only if you tick the box — it starts off, so an episode jimaku has only in the other kind waits in **Needs you**, one click from taking it |
| **Favourite release groups** | One line of names, commas between — the name in brackets a subtitle file starts with, like `[NanakoRaws]`. Their files are tried first, the first named first. **NanakoRaws** is there until you change it; empty means hato's own order. It only changes the order: your format still comes first, and the timing check still decides which file fits your copy |
| **Update automatically** | On by default. New versions are signed, downloaded and checked quietly — the window never restarts under you. **Settings → Updates** has *Check now*, and *Go back* to the version before. From source, hato only says a new version is out: `git pull` |

> **A note about airing shows.** For a season still going out, the subtitle is
> published hours to days *after* the episode. Watching works best on finished shows;
> for airing ones the daily sweep catches up.

---

## With Surasura

If [Surasura](https://github.com/SonicSandbox/surasura) is installed on the same
computer, hato hands it each new subtitle. There is nothing to set up and no folder
to pick: Surasura says where its library wants subtitles, and hato copies each new
one there, in a folder of its own per show. The subtitle beside your video stays
where it is.

With each copy hato tells Surasura what it is — which video it belongs to, and
whether tsubasa timed it to that video or it came another way (taken out of the
video itself, say) — so Surasura knows how far to trust its timing when it makes
cards from it.

One switch in the window, **Hand new subtitles to Surasura**, turns it off. Off,
nothing is copied and Surasura is told nothing; files already copied stay in
Surasura's library. If Surasura's library is out of reach for a while — a drive
asleep — the copy waits and is tried again on the next runs.

**If Surasura is not installed, none of this exists.** hato does exactly what it
did before, and nothing in the window asks about it.

> Before 1.1.0 this was a folder you picked by hand, and hato only copied into it.
> That picker is gone: Surasura names its folder now.

**Since 1.2.0 Surasura can ask, too.** For the videos in its library still waiting for
a subtitle, Surasura hands hato the list, and hato looks for each one on jimaku and
answers for every video — found, not there yet (and when it will look again), or why
it could not look. Nothing to set up: Surasura sees that this hato can do it and asks.

A new setting, `write_beside_video` (on by default), decides where a finished subtitle
goes: on, beside the video as always; off (`hato config --set write_beside_video=false`),
into a folder of hato's own, one per video folder, and nothing is written into your
media folders. A subtitle already beside a video still counts as found either way.

---

## Every answer is inspectable

Click any row to see what happened — how far it was shifted and from where, what the
timing verdict was, what was written and what it was checked against. And **Open
video** plays it.

<p align="center">
  <img src="gui-shots/02-subtitles-expanded.png" width="100%" alt="an expanded row showing the timing detail behind one subtitle">
</p>

---

## It won't do the same work twice

- A video that already has a Japanese subtitle is **skipped before any request** —
  `.ja`, `.jpn`, `.Japanese` and `.jp` all count.
- A subtitle named exactly like the video, with no language in its name, is **read**:
  clearly Japanese text counts as already there. If hato can't tell, it fetches.
- A video whose container already carries a Japanese text track needs nothing.
- A show that resolves cleanly is **remembered**, and later runs reuse it.
- An episode jimaku does not have yet is retried tomorrow, not every run.

jimaku allows 25 requests a minute and failed requests count, so hato treats the
network as the scarce resource and the disk as free. **The cost scales with how many
SHOWS you have, not how many episodes** — identifying one show takes 1 call when the
first guess lands, 2 for live action, and up to 3 plus 2 to a second service when it
has to work harder.

> ⚠ **"Remembered" is not "once and never again."** A show is looked up again if the
> entry turns out to hold nothing, 404s, or fails timing on every episode — hato
> deliberately forgets a bad answer rather than keeping it. And listing an entry's
> files costs one call per show per run. Downloads themselves are unmetered and need
> no key.

### Everything it talks to

- **jimaku.cc** — finding, listing and downloading subtitles. The key is for this.
- **assrt.net**, then **OpenSubtitles** — only for a **Chinese** library, each on your
  own key: searching by the show's title, then the files it picks. Never for Japanese.
- **Kitsu** — the second service above, only when a show's name is hard to place.
- **GitHub** — the update check, and the new version's download when there is one.
- **The anime-relations list**, from `raw.githubusercontent.com` — which episode
  numbers of a season a group's running count stands for (episode 29 of a group
  that never restarted counting can be season 2's first). A copy ships inside hato;
  a newer one is fetched **at most once a week**, beside the update check, and
  **never during a run**. A download that fails or looks wrong is thrown away and
  hato keeps the copy it had.

Set `HATO_NO_NETWORK=1` and hato makes none of these calls — the list included.

---

## What it will not do

- **Write anything it isn't sure about.** Nothing is written unless tsubasa's timing
  verdict holds.
- **Leave scratch files in your media folder.** Downloads and unpacking happen in a
  cache directory. Only the finished file goes near your videos.
- **Delete your files.** Ever.
- **Re-encode or convert a subtitle.** `.ass` stays `.ass`, in its original encoding.
- **Sync a video with no subtitle track at all.** There is nothing to check the timing
  against, so those are skipped and reported — not guessed at.
- **Redistribute anything.** Subtitles are downloaded to your machine, at your
  request.

---

<details>
<summary><b>The command line</b> — everything the window does, scriptable</summary>

<br>

The window is a front end. All of it works from a terminal.

> ⚠ **Write it the way your install actually provides it.** From a clone that
> is `python -m hato`; from the Windows download it is `hato-cli.exe`, beside
> `hato.exe`. Nothing puts a bare `hato` on your PATH. The examples below use
> `python -m hato`.

```bash
python -m hato ~/Anime/Some\ Show      # one folder, recursive
python -m hato ~/Anime/A ~/Anime/B     # several
python -m hato                         # every folder in your config
python -m hato ~/Anime --dry-run       # plan it; download nothing, write nothing
```

**Start with `--dry-run`.** It identifies every show, says what it *would* fetch, and
touches nothing.

A real run looks like this:

```
hato  ~/Anime/Katainaka S2                                     24 videos

  片田舎のおっさん、剣聖になる  S2
  ↳ parsed "Katainaka no Ossan Kenseininaru" → jimaku entry 3841
                                                    2 API calls · 26 files listed

  ✗  07   NOT FOUND   jimaku 3841 has no episode 7 — will retry after 2026-09-14
  ✗  12   REFUSED     2 candidates fetched, both failed timing (81%, 74% match)

  ⊙  01 02 05         subtitle already present — skipped, no request made
```

Subtitles land beside the video as `<video>.ja.<ext>` — the one naming form Plex,
Jellyfin and Emby all document. The original download is kept separately, so a
subtitle you delete can be re-synced with no network calls at all.

### Flags worth knowing

| | |
| --- | --- |
| `--out DIR` | Write there instead of beside the video, mirroring the source tree |
| `--candidates N` | How many candidates to try before giving up. Default 3 |
| `--force` | Ignore the state DB — re-try past refusals, re-query past misses |
| `--archives` | Open `.zip` / `.7z` / `.rar` candidates. **Off by default** — unpacking a stranger's archive is opt-in |
| `--lang CODE` | Default `ja` |
| `--json` | NDJSON, one object per video, then one for the run |
| `--quiet` | Print nothing; the log is the record. What a scheduled run uses |

Archive support needs the two guarded extras, **with their floors** — the `.7z` stall
guard reaches into py7zr's internals and fails closed without them, so an older release
unpacks nothing:

```bash
pip install "py7zr>=1.1.3" "rarfile>=4.0"
```

`.rar` additionally needs an external `unrar` (or `unar`, `7z`, `bsdtar`) on your PATH.
Without any of these, archive candidates are skipped with a message that names the
flag — nothing errors.

### Subcommands

Each answers one question, and most cost nothing:

```
python -m hato doctor       is the live API still what we think? every gate, measured
python -m hato identify     which jimaku entry is this video? the entry, its score, the cost
python -m hato files        every file on one jimaku entry, with sizes
python -m hato align        which of an entry's files could be which video in a folder
python -m hato rank         the order one episode's candidates would be tried in, and why
python -m hato sync         sync ONE subtitle against ONE video, print what tsubasa said
python -m hato state        what the state DB remembers, and when each miss is retried
python -m hato blacklist    never fetch for this video — and the way back
python -m hato cache        where the working cache is and how big it has got
python -m hato config       the resolved config; or check that the key resolves
python -m hato key          where the key comes from, or set one
python -m hato extract      unpack one archive into the cache and list what came out
python -m hato pairings --json   what hato has handed to Surasura (Surasura asks this)
```

### Scheduling it yourself

**If you installed the app, you do not need any of this** — the **every day at**
switch in Settings (the same one sits in the title bar) registers a scheduled task
named `hato` for you, with the battery settings below already set, and switching it
off removes it. The task starts `hato-watch.exe --scheduled`, which runs the scan
with no console window. **Start with Windows** keeps the watcher running. This
section is for driving it yourself.

```bash
python -m hato --quiet          # from a clone: cron, a systemd timer, Task Scheduler
hato-cli.exe --quiet            # from the Windows download
```

On Windows from a clone, point Task Scheduler at `hato-run.cmd` — ⚠ that launcher is
part of the repository and is **not** in the standalone zip, where `hato-cli.exe` is
the thing to point at.

Set `-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable`. The
default is *don't start on battery*, and a task that never ran reports the same
`Last Result: 0` as one that succeeded. **Read hato's own log**
(`%LOCALAPPDATA%\hato\hato.log`), never the scheduler's result code.

</details>

---

## Related

[**tsubasa**](https://pypi.org/project/tsubasa-sync/) — the engine underneath. Pairs
subtitles to videos and re-times them by cue timing rather than text, so it works in
any language. Useful on its own, and it never touches the network.

---

## Licence

GPL-3.0-or-later. See `LICENSE`, and `THIRD_PARTY_LICENSES.md` for dependencies.

Subtitle content on jimaku is user-uploaded fansub work with no stated licence. hato
downloads it to your machine at your request and redistributes nothing.
