# Third-party notices

Biniru Music Lab itself is MIT licensed (see [LICENSE](LICENSE)). It **bundles no third-party code or models**; the
only third-party files it carries are four fonts for the lyric video (below, each under the SIL Open Font License).
Everything else is installed or downloaded by you, from its makers, and stays under its own licence. This list says
what the studio uses and where the licence is. It is not legal advice.

## Fonts (bundled in `web/fonts`, for the lyric video)

Unchanged copies from the [Google Fonts repository](https://github.com/google/fonts). Each comes with its licence
text next to it (`web/fonts/OFL-*.txt`). The OFL lets you use them freely, also in the videos you make and sell; it
does not let anyone sell the fonts themselves.

| Font | Made by | Licence |
|---|---|---|
| Anton (`Anton-Regular.ttf`) | The Anton Project Authors | SIL Open Font License 1.1 |
| Montserrat (`Montserrat.ttf`, variable) | The Montserrat Project Authors | SIL Open Font License 1.1 |
| Nunito (`Nunito.ttf`, variable) | The Nunito Project Authors | SIL Open Font License 1.1 |
| Playfair Display (`PlayfairDisplay.ttf`, variable) | The Playfair Display Project Authors (Reserved Font Name "Playfair Display") | SIL Open Font License 1.1 |

Letters these fonts do not have (Chinese, Japanese, Korean, …) are drawn with the fonts of your own Windows; those are
used on your PC only and are not part of the studio.

Checked on 18 December 2026 against the installed versions and the licence files in their repositories.

## Models (downloaded in the page, from HuggingFace)

| Model | Used for | Licence of the weights |
|---|---|---|
| ACE-Step 1.5: the starter pack [`ACE-Step/Ace-Step1.5`](https://huggingface.co/ACE-Step/Ace-Step1.5) and the other `ACE-Step/acestep-*` models | Create, Remix | MIT |
| Qwen3-Embedding-0.6B (inside the ACE-Step starter pack) | text encoder of ACE-Step | Apache-2.0 (Qwen) |
| ScragVAE [`scragnog/Ace-Step-1.5-ScragVAE`](https://huggingface.co/scragnog/Ace-Step-1.5-ScragVAE) (optional decoder) | another sound for ACE-Step | MIT |
| YuE2-3B and YuE2-Vae [`m-a-p/YuE2-3B`](https://huggingface.co/m-a-p/YuE2-3B), [`m-a-p/YuE2-Vae`](https://huggingface.co/m-a-p/YuE2-Vae) (optional) | Create with YuE2, Cover | CC BY-NC 4.0, **plus** an extra permission for individual creators (see below) |
| SheetSage2 [`m-a-p/SheetSage2`](https://huggingface.co/m-a-p/SheetSage2) with MERT-v2 (optional) | reading the melody of a song for Cover | CC BY-NC 4.0 |
| ACE Music v1 Flash [`ACE-Music/ACE-Music-V1-Flash`](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash) (optional), made by [ACE Music](https://acemusic.ai) | Create with Flash | ACE Music v1 Flash Community License with its Acceptable Use Policy (see below) |

**ACE Music v1 Flash** is made by [ACE Music](https://acemusic.ai) (TimeDomain, Inc.). "ACE Music v1 Flash is licensed
under the ACE Music v1 Flash Community License Agreement, Copyright © 2026 TimeDomain, Inc. All Rights Reserved."
Its language model is derived from Qwen3.5-2B-Base by the Qwen team (Apache-2.0).

- **Written permission.** Section 4.3 of that licence asks for a separate licence for an application built mainly
  for making music. ACE Music gave Biniru Music Lab that permission in writing (21 December 2026), free of charge, on
  four conditions: Biniru Music Lab stays free, open source and non-commercial; everything runs on the user's own
  PC, without a hosted service or an API; users download the weights themselves from ACE Music's official Hugging Face
  page and accept the Community License and the Acceptable Use Policy; and "ACE Music" with a link to acemusic.ai is
  shown where music is made, on the about page and here. **The permission is for Biniru Music Lab.** A fork, a
  version with payments or donations, or a version that offers Flash to others over a network is not covered: ask
  ACE Music first (support@acemusic.ai).
- **In short** (the full text is shown before the install, and kept in `install/flash-license.txt` and next to the
  weights): you may use the songs you make, also commercially; ACE Music claims no rights in them, and you are
  responsible for them. You may not use the weights or the songs to train, distil or improve other AI models, and
  you must follow the Acceptable Use Policy: no imitating a real singer or artist without their consent, nothing
  illegal or infringing, no content that harms minors, no extremism, harassment, election or health deception.
  When your yearly revenue first exceeds USD 500,000, you tell ACE Music within 30 days and need their licence after
  90 days. Labelling songs as AI-made is encouraged, not required.

**YuE2, in short** (the full text is `MODEL_LICENSE` in the YuE repository): personal users, content creators and
musicians acting as individuals may use the weights free of charge and may publish, sell and license what they
make with them, under responsible-use conditions (no fraud, harassment or deceptive impersonation). This does not
let companies use the weights commercially: they need a licence from the makers. Academic use is free for
non-commercial research and education. Crediting YuE2 (or #YuE2) on what you share is encouraged, not required.

**Sounds (LoRA / LoKr)** from other makers, found in the page on HuggingFace: each has its **own** licence, shown
before you download it. Sounds without a licence are hidden unless you ask for them, because it is not clear what
you may do with music made with them.

## Programs the studio runs (installed by you)

| Program | Licence | How the studio uses it |
|---|---|---|
| [ACE-Step 1.5](https://github.com/ACE-Step/ACE-Step-1.5) (code) | MIT | imported from your ACE-Step folder, never changed |
| [YuE](https://github.com/multimodal-art-projection/YuE) (code, optional) | Apache-2.0 | run as a separate program in its own environment, including its `abc_tools.py` |
| [ACE Music v1 Flash](https://github.com/ACE-Music/ACE-Music-V1-Flash) (code, optional) | Apache-2.0 | run as a separate program in its own environment (`app/flash_runner.py` follows its `acemusic/generate.py`) |
| SheetSage2 (code, optional) | see its repository | run as a separate program in its own environment |
| [FFmpeg](https://ffmpeg.org) | LGPL or GPL, depending on the build you install | run as a separate program (MP3, m4a, the sound under a lyric video); not bundled |

## What the installer downloads (choice 1 in Start-BiniruMusicLab.bat)

Nothing of this is in the Biniru Music Lab download. The installer fetches it from its makers into
`%LOCALAPPDATA%\BiniruMusicLab`, at fixed versions, each checked against a pinned size and sha256.

| What | From | Licence |
|---|---|---|
| uv 0.11.4 (installs Python and the packages) | [astral-sh/uv releases](https://github.com/astral-sh/uv/releases/tag/0.11.4) | MIT or Apache-2.0 |
| Python 3.12.13 (python-build-standalone, through uv) | [astral-sh/python-build-standalone](https://github.com/astral-sh/python-build-standalone) | PSF License (and the licences of the libraries it includes) |
| ACE-Step 1.5, commit `6d467e4` (code) | [ACE-Step/ACE-Step-1.5](https://github.com/ACE-Step/ACE-Step-1.5) | MIT |
| AMD's PyTorch for Windows: torch, torchvision, torchaudio, rocm_sdk (ROCm 7.2) | [repo.radeon.com](https://repo.radeon.com/rocm/windows/rocm-rel-7.2/) | PyTorch BSD-3-Clause; ROCm components under AMD's licences (MIT and others, see the files in the packages) |
| The other Python packages of `install/lock-amd-rocm72.txt` | [PyPI](https://pypi.org) | each its own licence (in its `.dist-info` folder) |
| FFmpeg 8.0.1 "essentials" build by Gyan Doshi | [GyanD/codexffmpeg](https://github.com/GyanD/codexffmpeg/releases/tag/8.0.1) | GPL-3.0 (this build); its licence file comes with it in `ffmpeg\` |

The studio runs FFmpeg as a separate program; it is not linked into Biniru Music Lab.

## What the YuE2 install downloads (Models & settings › Models › YuE2 › Install)

Only when you click it, after the page shows the licence. Into `%LOCALAPPDATA%\BiniruMusicLab\yue2`, each file
checked against a pinned size and sha256.

| What | From | Licence |
|---|---|---|
| YuE, commit `1116bea` (code, including `abc_tools.py`) | [multimodal-art-projection/YuE](https://github.com/multimodal-art-projection/YuE) | Apache-2.0 |
| YuE2-3B and YuE2-Vae weights, at a fixed revision | [m-a-p on HuggingFace](https://huggingface.co/m-a-p/YuE2-3B) | CC BY-NC 4.0 plus the makers' permission for individual creators (`MODEL_LICENSE`) |
| SheetSage2 (code and weights) and MERT-v2-FullSong weights, at a fixed revision | [m-a-p/SheetSage2](https://huggingface.co/m-a-p/SheetSage2), [m-a-p/MERT-v2-FullSong](https://huggingface.co/m-a-p/MERT-v2-FullSong) | CC BY-NC 4.0 |
| Python 3.11.15 (through uv), PyTorch 2.8.0 and torchaudio for the processor | python-build-standalone, [download.pytorch.org](https://download.pytorch.org/whl/cpu/) | PSF License; BSD-3-Clause |
| AMD's PyTorch for Windows (the same files as the engine) and the packages of `install/lock-yue2.txt` and `install/lock-sheetsage2.txt` | repo.radeon.com, PyPI | as above; each package its own licence |

## What the ACE Music v1 Flash install downloads (Models & settings › Models › ACE Music v1 Flash › Install)

Only when you click it, after the page shows ACE Music's Community License and Acceptable Use Policy in full. Into
`%LOCALAPPDATA%\BiniruMusicLab\flash`, each file checked against a pinned size and sha256.

| What | From | Licence |
|---|---|---|
| ACE Music v1 Flash v0.3.4, commit `9fecf3f` (code: only `acemusic\`, `pyproject.toml`, `LICENSE`, `README.md`) | [ACE-Music/ACE-Music-V1-Flash](https://github.com/ACE-Music/ACE-Music-V1-Flash) | Apache-2.0 |
| The weights `lm`, `dit` and `decoder`, with `LICENSE`, at revision `24af681` | [ACE Music on Hugging Face](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash) | ACE Music v1 Flash Community License (above) |
| Python 3.14.3 (through uv) | python-build-standalone | PSF License |
| AMD's PyTorch for Windows for ROCm 10.1 (torch 2.14, torchvision, torchaudio, rocm_sdk, and the files for your card's chip: `install/flash-amd.json`) | [stable.repo.amd.com](https://stable.repo.amd.com/rocm/whl-next/) | PyTorch BSD-3-Clause; ROCm components under AMD's licences |
| The other Python packages of `install/lock-flash.txt` (among them Transformers, flash-linear-attention, triton-windows) | PyPI | each its own licence (in its `.dist-info` folder) |

## Python packages (installed with ACE-Step or by the installer, not bundled)

| Package | Licence |
|---|---|
| PyTorch | BSD-3-Clause |
| FastAPI | MIT |
| Starlette | BSD-3-Clause |
| uvicorn | BSD-3-Clause |
| pydantic | MIT |
| NumPy | BSD-3-Clause (and compatible) |
| SciPy | BSD-3-Clause |
| soundfile | BSD-3-Clause |
| huggingface_hub | Apache-2.0 |
| python-multipart | Apache-2.0 |
| safetensors | Apache-2.0 |

The icon by the clock uses only Windows itself (through Python's `ctypes`), no extra package.

## Online services (only when you click)

- [HuggingFace](https://huggingface.co): downloading models and sounds, searching for sounds.
- [lrclib.net](https://lrclib.net): **Find lyrics** in Cover. Only the artist and the title are sent.
- [GitHub](https://github.com/Biniruprojects/biniru-music-lab-looks): **Browse community looks…** reads the list of
  community looks, their pictures and the zip you add; **Share with the community…** reads the same list (is the name
  free?) and opens its form in your browser.
  Every community look has its own licence (MIT, CC0 or CC-BY), shown with it.
