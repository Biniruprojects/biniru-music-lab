# Biniru Music Lab

A music studio for **ACE-Step 1.5** (and optionally **YuE2** and **ACE Music v1 Flash**, made by
[ACE Music](https://acemusic.ai)) that runs on your own PC. You get a Suno-style page in your browser, but no account,
no credits and no upload: the songs are made on your own graphics card and stay on your disk.

It was made on and for an **AMD graphics card on Windows (ROCm)**, where most music tools assume NVIDIA.

**Website, with songs made with it:** [musiclab.biniruprojects.com](https://musiclab.biniruprojects.com)

> **Tested on:** Windows 11 · AMD Radeon RX 9070 (16 GB) · ROCm 7.2 · Python 3.12.
> NVIDIA cards and Linux have **not** been tested by us. ACE-Step itself supports them, but parts of this studio are
> Windows only (the icon by the clock, the graphics card panel).

## What it does

- **Create** songs from a style and lyrics, or instrumentals. Several at once, with your own title, a list of
  styles and your own saved styles.
- **Remix** a song you have into a new style, the whole song or a part of it. A slider sets how much of the original
  stays.
- **Create with ACE Music v1 Flash** (optional, by [ACE Music](https://acemusic.ai)): their top model, ACE Music v1,
  in the edition made to run on your own PC. Songs sung in 30 languages or instrumental, up to 10 minutes, without
  the starter pack. Flash plans the parts of a song first. On the RX 9070 a song of one minute takes about 30 seconds
  once it runs.
- **Cover a song** with YuE2: the melody stays, the style and the lyrics are new. The studio reads the song
  (SheetSage2), can look up its lyrics on lrclib.net, and fits the lyrics to the parts of the song.
- **Library**: play, compare up to four songs at once, stars and favorites, playlists, projects with notes,
  export and import. Every song keeps its recipe (every setting), so you can make it again.
- **Audio tools**: trim, fade, loudness to -14 LUFS, export as WAV, FLAC or MP3.
- **Timed lyrics**: when every word is sung, read from the music model itself. New ACE-Step songs get it while they
  are made; any other song with lyrics through ⋯ › Time the lyrics. Download as LRC (per line or per word, for
  karaoke) or as SRT subtitles. The timing is close, not perfect: a word can be a little early or late. Put it right
  in ⋯ › Edit the lyric timing: drag a word, move it with the arrow keys, or tap along while the song plays.
- **Lyric videos**: ⋯ › Make a lyric video… (or Download ▾) opens the song in a tab of its own (the library stays one
  click away, and several videos can stay open). Preview, the timing editor, font, format (16:9, 9:16 for TikTok and
  Shorts with their buttons kept free, 1:1) and 1080p or 4K. Make the video draws and codes it on your graphics card in the page
  itself and puts the song's sound under it: an MP4 next to the song. Everything saves by itself; after a restart the
  same tabs open again. Looks: **Plain**, **Kinetic Type** (the letters are the design: rows as wide as the picture,
  words that slam in and stretch on long notes, the chorus turned inside out), **Particle Words** (every line forms
  out of 60,000 particles and bursts away, a ring of sparks follows the voice), **Neon Grid** (synthwave: chrome letters,
  a banded sun, a grid that runs at you), **Tunnel Flight** (the words fly at you through a tunnel of light; the speed
  follows the music and a drop goes to light speed) and **Liquid Dream** (a psychedelic liquid the words break through
  when they are sung). A look is a folder with a JSON file and a few GLSL shaders, never code that runs in the page:
  see [docs/LOOK-FORMAT.md](docs/LOOK-FORMAT.md) to make your own, or press **Make a look with AI…** for a ready
  prompt for Claude, ChatGPT or another assistant. Share any look as a zip, and add one someone shared with **Add a
  look…** (it is checked first).
- **Models and sounds**: download models from the page. Find LoRA "sounds" for ACE-Step 1.5 on HuggingFace, with
  their licence shown before you download (LoRAs made for ComfyUI are converted).
- **Graphics card panel**: load, temperature, power and video memory per program, live. A benchmark with a score
  card you can share.
- **No black window**: the studio runs in the background with an icon by the clock (right-click: Restart, Show the
  log, Quit).

## Privacy

The studio listens on `127.0.0.1` only. Nobody else on your network can open it. Other websites in your browser
cannot use it either: it only takes requests from its own page. No accounts, no tracking, no analytics.

It only goes on the internet when you click for it:

- downloading a model or a sound, or searching for sounds: huggingface.co;
- **Find lyrics** (Cover) and **Find on LRCLIB** (Time the lyrics): lrclib.net, sending only the artist and the
  title.
- **Browse community looks…** (Lyric video): GitHub, to read the list of community looks and their pictures, and the
  zip of a look you add. Nothing about you is sent (GitHub does see your internet address, as every website does).
- **Share with the community…** reads that same list from GitHub (is your look's name still free?), then opens
  GitHub's form in your browser; what you send there, you send yourself.

## What you need

- Windows 11, 64-bit.
- An AMD Radeon graphics card of the RX 7000 or RX 9000 series. We test on 16 GB of video memory. The XL models
  need about 15 GB; Standard needs less. The page shows what fits your card.
- Memory (RAM): 16 GB works; the studio then uses the smaller songwriter (1.7B). With 24 GB or more it uses the 4B.
  Measured while making songs: about 13 GB in use with the 1.7B, about 20 GB with the 4B.
- Disk space: about 30 GB for the music engine (12 GB) and the starter pack (10.1 GB); one XL model is about
  20 GB more.
- Optional: **YuE2 + SheetSage2**, for Cover and for YuE2 songs (see below).
- Optional: **ACE Music v1 Flash**, about 16 GB more on disk (see below).

## Install

1. **[Download the zip](https://github.com/Biniruprojects/biniru-music-lab/releases/latest) and unpack it** (or
   `git clone` this repository).
2. **Double-click `Start-BiniruMusicLab.bat`.** Windows may ask whether you want to run it (a file from the
   internet): click **Run**, or **More info** › **Run anyway**.
3. **No ACE-Step on this PC yet? Press 1.** The installer puts the music engine in
   `%LOCALAPPDATA%\BiniruMusicLab` (about 4 GB to download, 10 to 30 minutes, once):
   - it **checks the PC first**, before any big download: Windows 11, the graphics card, the AMD driver (26.1.1 or
     newer), free space and memory;
   - it gets its **own** uv (0.11.4) and Python (3.12.13), ACE-Step 1.5 (commit `6d467e4`), AMD's PyTorch for
     Windows (ROCm 7.2) and the other packages at **exactly** the versions we test with
     ([install/lock-amd-rocm72.txt](install/lock-amd-rocm72.txt): every package with its sha256, checked again after
     installing), and ffmpeg 8.0.1.
     Nothing outside that folder changes: no PATH, no registry, no other Python;
   - downloads that stop **continue** where they stopped, and starting again goes on with the step that was not done;
   - at the end it **tests the graphics card**: a sum on the card, checked against the processor;
   - everything goes to `logs\install.log`, with your user folder written as `%USERPROFILE%`.

   **Already have ACE-Step 1.5?** Press **2** and choose its folder (with `venv_rocm`, `.venv` or
   `python_embedded` in it). The studio uses that same Python; it needs nothing extra. Then ffmpeg must be on the
   PATH for MP3 downloads (for example `winget install --id Gyan.FFmpeg -e`).
   **NVIDIA:** the installer is for AMD only. ACE-Step's own Windows package for NVIDIA
   ([ACE-Step-1.5.7z](https://files.acemusic.ai/acemusic/win/ACE-Step-1.5.7z)) can be chosen with **2**. We could
   not test that: we have no NVIDIA card.
4. An icon appears by the clock and the page opens by itself. Don't see the icon? Click the **^** arrow next to the
   clock; drag the icon onto the taskbar to keep it in sight.
5. On the first start there is no model yet: the page opens **Models & settings** and offers the starter pack
   (10.1 GB). You can close the panel while it downloads; the top right shows how far it is.

**Remove**: Quit, double-click `install\Uninstall.bat` (it removes only the engine folder, after asking), then
delete the studio folder (copy `library\` first if you want to keep your songs).

The simple step-by-step guide is in [GETTING-STARTED.txt](GETTING-STARTED.txt).

### YuE2 + SheetSage2 (Cover, and songs from lyrics with YuE2)

**Models & settings › Models › YuE2 › Install** (about 15 GB to download; 15 GB on disk next to the engine, up to 27 GB
with your own ACE-Step folder). The page first shows the
licence: the weights are **CC BY-NC 4.0** (non-commercial), with an extra permission from YuE2's makers for
individual creators (see Licences below). Then `install\install_yue2.py` puts an exact copy of our working YuE2 in
`%LOCALAPPDATA%\BiniruMusicLab\yue2`, the same way the engine installer works: YuE (commit `1116bea`), its own
environment with AMD's PyTorch ([install/lock-yue2.txt](install/lock-yue2.txt)), SheetSage2's own environment on the
processor ([install/lock-sheetsage2.txt](install/lock-sheetsage2.txt)), and the weights at fixed versions, every
file checked against its sha256 ([install/yue2-files.json](install/yue2-files.json)). A bar shows each step; Stop and
Install again continue where it stopped; the log is `logs\install-yue2.log`. When it is done, click **Restart now**.
It needs an AMD Radeon RX 7000 or RX 9000 card, like the engine.

**Your own YuE2 instead?** YuE2 and SheetSage2 each run in their **own** Python environment, so they never change
the ACE-Step install. The studio expects this layout (set the folder under Models & settings › Settings › Paths, or
`"yue_home"` in `settings.json`):

```
yue2\
  YuE\                  git clone https://github.com/multimodal-art-projection/YuE
  venv\                 Python 3.12 + PyTorch for your card + the YuE package (pip install -e YuE)
  venv-ss2\             Python 3.11 + SheetSage2's requirements (the CPU is fine)
  models\SheetSage2\    https://huggingface.co/m-a-p/SheetSage2
  hf\                   HuggingFace cache: YuE2-3B, YuE2-Vae and MERT-v2-FullSong, downloaded once
```

The studio runs YuE2 and SheetSage2 **offline**, so the models must be in `hf\` before the first cover. When it is
all there, Models & settings shows **YuE2 + SheetSage2** with a ✓.

### ACE Music v1 Flash (songs in 30 languages, by ACE Music)

[ACE Music v1 Flash](https://github.com/ACE-Music/ACE-Music-V1-Flash) is made by [ACE Music](https://acemusic.ai).
ACE Music gave Biniru Music Lab written permission to use it (December 2026), because Biniru Music Lab is free, open
source and runs only on your own PC; that permission does not carry over to forks (see
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)).

**Models & settings › Models › ACE Music v1 Flash › Install** (about 13 GB to download, 16 GB on disk). The page
first shows ACE Music's **Community License** and its **Acceptable Use Policy** in full: clicking Install accepts
them. In short: you may use the songs you make, also commercially, but not to train other AI models, and not to
imitate a real singer without their consent. Then `install\install_flash.py` puts Flash in
`%LOCALAPPDATA%\BiniruMusicLab\flash`: ACE Music's code (v0.3.4, commit `9fecf3f`), its own environment with Python
3.14 and AMD's PyTorch for ROCm 10.1 for your card's chip ([install/lock-flash.txt](install/lock-flash.txt),
[install/flash-amd.json](install/flash-amd.json)), and the weights straight from
[ACE Music's Hugging Face page](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash) at a fixed revision, every file
checked against its sha256 ([install/flash-files.json](install/flash-files.json)). The last step makes a short test
song; the first time, that takes a few minutes (the graphics-card kernels are built once). The log is
`logs\install-flash.log`. While it installs, songs you add wait in line (the test song needs the whole graphics
card). When it is done, the row says **✓ Installed** and Flash is in the model list (if it says **Restart now**
instead, click that).

It needs an AMD Radeon RX 7000 or RX 9000 card with at least 8 GB of video memory. We tested it on the RX 9070; the
sets for the other chips (RX 9060, RX 7900, RX 7800/7700, RX 7600 and the Radeon 890M/8060S) come from AMD but were
not tested by us. Flash loads for every job (about half a minute), then makes a minute of song in about 30 seconds
on the RX 9070. Every song made with it keeps Flash's own plan in its recipe.

## Start, stop, update

- **Start**: double-click `Start-BiniruMusicLab.bat`. Double-click it again while it runs: it only opens the page.
- **The icon by the clock**: click = open the page. Right-click = Restart, Show the log, Quit. Windows often hides
  new icons behind the **^** arrow next to the clock.
- **In the page**: Models & settings › Settings › Biniru Music Lab has Restart, Quit, Copy log and Open the log
  folder.
- **Update**: Quit first. Extract the new zip into the folder that **holds** your folder BiniruMusicLab (not into
  BiniruMusicLab itself: the zip has that folder inside) and choose *Replace the files in the destination* (or
  `git pull`). Your songs, models and settings stay: never delete `library\`, `models\`, `loras\`,
  `ACE-Step-1.5\` or `settings.json`. A running studio notices new files: the page then says *"Biniru Music Lab was
  updated"*, with a Restart button.
- **Something went wrong?** Models & settings › Settings › **Copy log**, then open an issue on the
  [Issues](https://github.com/Biniruprojects/biniru-music-lab/issues) page: what you did, what happened, and the
  log. Check the log first: it can contain folder names from your PC. If the studio is not running, the log is
  `logs\music-lab.log` in the studio folder.

## Folders and settings

| What | Where |
|---|---|
| Paths (ACE-Step, YuE2, models, sounds, library) | `settings.json`, written by Models & settings › Settings › Paths |
| Everything you make | `library\` |
| Models | `models\checkpoints\` (ACE-Step's own layout) |
| Sounds (LoRA / LoKr) | `loras\` |
| The log of the last two starts, and of the installer | `logs\` |
| The music engine the installer put down (ACE-Step in `ace\`, its environment in `ace\.venv\`, Python, ffmpeg) | `%LOCALAPPDATA%\BiniruMusicLab\` |

Environment variables override `settings.json`: `MUSICLAB_ACE_ROOT`, `MUSICLAB_YUE_HOME`, `MUSICLAB_MODELS`,
`MUSICLAB_LORAS`, `MUSICLAB_LIBRARY`, `MUSICLAB_PORT` (default 7870). `MUSICLAB_ENGINE_DIR` moves the engine folder
(for testing the installer).

## Licences

- **Biniru Music Lab** itself: MIT, see [LICENSE](LICENSE).
- **No models are included.** You download them from their makers, and their licences apply to them. In short:
  ACE-Step 1.5 is MIT. The YuE2 weights are CC BY-NC 4.0, with an extra permission for individual creators,
  including selling what you make; companies need a licence from its makers. The SheetSage2 and MERT-v2 weights are
  CC BY-NC 4.0. ACE Music v1 Flash comes with ACE Music's Community License and Acceptable Use Policy (you may use
  what you make, also commercially; not to train other AI models). Every sound (LoRA) has its own licence, shown
  before you download it.
- Details and links: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). This is not legal advice: read the licences
  themselves when it matters.

## For developers

- Plain HTML, CSS and JavaScript in `web\`, without a build step. A FastAPI server in `app\`.
- `app\launcher.py` starts the server without a window and keeps the icon by the clock (ctypes, standard library
  only).
- Tests: `python -m unittest tests.test_studio` (and the other `tests\test_*.py`), run with ACE-Step's Python from
  the studio folder. The tests and some comments are in Dutch, the maker's language.
- The installer: `install\Install.bat` (Windows' own curl, tar and certutil; uv checked against its published
  sha256) and `install\install.py` (standard library only). Every download has a pinned size and sha256. The Python
  packages are installed with `uv pip sync --require-hashes`: each line of the three `install\lock-*.txt` files
  carries the sha256 PyPI publishes, and the two packages that only come as source (AMD's `rocm`, `pretty-midi`) are
  built with the hashed tools of `install\build-constraints.txt`.
  `tests\test_installer.py` tests resuming, broken connections and the PC check with a local server.
- One job at a time on the graphics card: 16 GB is too little for two models at once.
- Model downloads are pinned to one checked version per repository (`app\models.py`, `REVISIONS`): ACE-Step loads
  its models with `trust_remote_code`, so new code in a model repository never runs unseen.

## Credits

ACE-Step 1.5 by ACE Studio and StepFun. YuE2, SheetSage2 and MERT by the Multimodal Art Projection team (m-a-p).
ACE Music v1 Flash by [ACE Music](https://acemusic.ai).
Lyrics search by [lrclib.net](https://lrclib.net). Audio conversion by [FFmpeg](https://ffmpeg.org). Lyric video
fonts: Anton, Montserrat, Nunito and Playfair Display (SIL Open Font License, see THIRD-PARTY-NOTICES.md).

Made by Biniru Projects · [musiclab.biniruprojects.com](https://musiclab.biniruprojects.com)
