# Making a look for the lyric video

A **look** is how a lyric video looks: the background, the letters, how the words light up, how the picture moves.
Biniru Music Lab draws every look itself, on your graphics card, from the song's timed lyrics. This page is for people
who want to make one.

A look is a folder with a `look.json` and one or more `.glsl` files. The JSON only **chooses** from the studio's own
building blocks (layers); the GLSL is your own drawing code, and it runs on the graphics card, where it can read
nothing but the numbers the studio gives it and write nothing but a colour. A look never contains JavaScript.

The looks that come with the studio are in `web/looks/`: `plain` (start there), `kinetic-type` (the letters are the
design), `particle-words` (the words are made of particles), `neon-grid` (synthwave, chrome letters), `tunnel-flight`
(the words fly at you through a tunnel) and `liquid-dream` (a psychedelic liquid the words break through).

## The folder

```
my-look/              the folder name is the look's key: lower case letters, digits and dashes
  look.json
  background.glsl     any names you like, as long as look.json names them
  grain.glsl
```

## look.json

```json
{
  "format": 1,
  "name": "My Look",
  "author": "Your name",
  "license": "MIT",
  "version": "1.0",
  "note": "One line: what it looks like.",
  "palettes": {
    "verse":  ["#0b1020", "#1f2b4d", "#f5f1e8", "#f0a63a"],
    "chorus": ["#170a1d", "#47184d", "#fff3f7", "#ff5c8a"]
  },
  "palette_by_style": [
    { "match": ["synthwave", "retrowave"], "verse": ["…4 colours…"], "chorus": ["…4 colours…"] }
  ],
  "layers": [
    { "type": "background", "shader": "background.glsl" },
    { "type": "typography", "style": "lines", "font": "montserrat" },
    { "type": "camera", "punch": 0.5, "breath": 0.3 },
    { "type": "post", "shader": "grain.glsl", "amount": 0.5 }
  ]
}
```

| key | what |
|---|---|
| `format` | always `1` |
| `name`, `author`, `version`, `note` | short texts (name at most 40 characters) |
| `license` | **required**: `MIT`, `CC0` or `CC-BY` (4.0). A look must be free to use and share. Never copy a shader from Shadertoy into a look: most of them are CC BY-NC-SA |
| `palettes` | 4 colours each: background top, background bottom, text, accent. `chorus` is optional (else the verse colours) |
| `palette_by_style` | optional: the first rule whose words appear in the song's style (as typed when it was made) gives the palettes. Up to 12 rules |
| `palette_change` | `glide` (default) or `cut`: the palette jumps at a new section |
| `bitrate` | `normal` (default: 8 Mb/s, 4K 26) or `high` (12 Mb/s, 4K 40) for a busy look: thousands of particles, a liquid. Measured: calm looks lose nothing at `normal`, and their videos are a third smaller |
| `layers` | first one `background`, optionally one `particles`, then one `typography`, optionally one `camera`, then up to two `post` layers, in that order |

The song's `[Chorus]`, `[Hook]`, `[Refrain]` and `[Drop]` lines use the chorus palette; the colours glide from one to the
other in 0.8 s (or jump, with `"palette_change": "cut"`). A chorus palette that swaps the background and the text
colours turns the picture inside out in the chorus (Kinetic Type does that).

### typography

| setting | values | default |
|---|---|---|
| `style` | `lines`, `justified-stack`, `particle-form`, `flyby`, `liquid-break` (see below) | `lines` |
| `fill` | `flat`, or `chrome`: a metal gradient with a horizon through the middle of the capitals (made from the palette); the glow keeps the word's own colour | `flat` |
| `warp` | 0 to 1: how much the letters ripple under the liquid (`liquid-break`) | 0.7 |
| `font` | `anton`, `montserrat`, `nunito`, `playfair` | `montserrat` |
| `upper` | `true`: CAPITALS | `false` (Anton always is) |
| `size` | 0.5 to 1.6 × the largest size of the format | 1.0 |
| `chorus_scale` | 1 to 1.4: the chorus that much bigger | 1.0 |
| `position` | `center`, `low` (lower part of the safe area) | `center` |
| `enter` | `fade`, `rise`, `slam` (hard, with a short overshoot), `cut` (there at once, gone at once) | `rise` |
| `shadow` | 0 to 1 | 0 |
| `stretch` | 0 to 1: a word sung longer than 0.6 s stretches sideways while it lasts (`justified-stack`) | 0 |
| `upcoming`, `sung`, `active` | `{ "color": 0-3, "alpha": 0-1, "glow": 0-1, "scale": 0.5-1.6 }`: words still to come, words sung, the word sung now. `color` is a place in the palette. For `active`, `scale` is the pop when the word starts, and `"hold": 0.5-1.6` the size it keeps while it is sung | text at 0.4 · text · accent with glow 0.45, scale 1.09 and hold 1 |

The styles:
- **`lines`**: the words in rows, centred.
- **`justified-stack`**: a line is a block of rows that are each as wide as the box, so short words grow big. The studio
  tries every way to break the line into rows and keeps the one that fills the box best (16:9 up to 3 rows, 1:1 up to 4,
  9:16 up to 5). A word that grows or stretches pushes the rest of its row along. With `chorus_scale`, the verse uses
  less of the box and the chorus all of it.
- **`particle-form`**: the words are made of the particles of the `particles` layer (which the look must have). The
  colours, alphas and the font count; glow, scale and shadow do not. The song's title over an instrumental intro is
  made of particles too.
- **`flyby`**: a line comes at you out of the distance (small and faint in the middle of the safe area), stays while it
  is sung, and flies past the camera when the next one comes.
- **`liquid-break`**: words still to come ripple as if under a liquid, the word being sung breaks through sharp, sung
  words slowly sink back; a line rises out of the liquid and melts back into it.

The studio does the layout itself: rows per format (16:9 up to 2, 1:1 up to 3, 9:16 up to 4), the safe area (in 9:16
the bottom 20 % and the right 15 % stay free for the buttons of TikTok and Shorts), long lines split into pages.

### particles

The particle engine of Particle Words. Free particles drift in a slow swirl; with `particle-form` they gather into the
letters of each line (each after its own small delay, so the letters fill in), the word being sung breathes with the
bass, and when the line leaves they burst outward (harder into a chorus) and the next line catches them.

| setting | values | default |
|---|---|---|
| `count` | 5000 to 80000 particles | 60000 |
| `trail` | 0 to 1: how long the trail behind a moving particle is | 0.6 |
| `size` | 0.5 to 2 | 1.0 |
| `dust` | 0 to 1: how much the free particles show | 0.5 |
| `flow` | 0 to 2: how fast the free particles drift | 1.0 |
| `burst` | 0 to 2: how hard a line is blown away | 1.0 |
| `ring` | `true`: a ring of sparks circles the word being sung (it leaves for the next word a little early) | `true` |

Without `particle-form` the particles are dust behind the words, and the ring still follows the voice.

### camera

`punch` (zoom on the kick), `breath` (zoom on the bass), `sway` (slow drift), all 0 to 1; `tilt` in degrees (-10 to 10);
`tilt3d` (0 to 1) turns the words a little in depth, breathing on the bass. The camera moves the words and the
particles, not the background. "Made with Biniru Music Lab" stays where it is.

## The shaders

You write one function; the studio writes the rest (the version, the inputs, `main()`).

```glsl
// background.glsl
vec3 background(vec2 uv) {          // uv: 0..1, (0,0) is bottom left
  return mix(u_pal[1], u_pal[0], uv.y) + u_pal[3] * u_kick * 0.2;
}
```

```glsl
// grain.glsl
vec3 post(vec2 uv, vec3 col) {      // col = the picture so far at uv; scene(uv) reads it anywhere
  return col + (lv_hash(floor(uv * u_res / 2.0)) - 0.5) * 0.08;
}
```

What every shader can read:

| name | what |
|---|---|
| `u_time` | seconds into the song |
| `u_bass`, `u_mid`, `u_high` | loudness of the low, middle and high sounds now, about 0..1 (1 = the loud 5 % of the song) |
| `u_kick` | 1 at a kick drum, dying away in about 0.12 s |
| `u_chorus` | 0 in a verse, 1 in a chorus, gliding between |
| `u_progress` | 0 at the start of the song, 1 at the end |
| `u_speed` | how fast the music "travels" now: about 0.35 when quiet to 1.2 when loud, × 1.5 in a chorus and × 3 in a `[Drop]` (it glides there in half a second) |
| `u_travel` | the distance travelled so far: `u_speed` added up over the song. Move things with it (`fract(z + u_travel)`) and they go faster when the music does |
| `u_res` | the size of the picture in pixels |
| `u_pal[4]` | the 4 palette colours now (verse and chorus mixed) |
| `scene(uv)` | post layers only: the picture so far |
| `lv_hash(p)` | a random number 0..1 for a position (the same every frame; fine for large coordinates too) |
| `u_amount` | post layers only: the layer's `amount` (the studio mixes for you) |

Not allowed (the check refuses the look): `#version`, `#extension`, `#pragma`, `#include`, `#line`, your own `uniform`,
`out`, or `main()`. `#define` is fine. At most 16 KB per file.

Keep it calm for the video encoder: noise that changes every frame costs a lot of bits (a 5-minute video got 20 % larger
from a dither that moved). Use `lv_hash` on the position only.

Make sizes follow the short side of the picture (`min(u_res.x, u_res.y) / 1080.0`), not its height: then a glow or a
line is as wide in 9:16 as in 16:9, and the same at 1080p and 4K. A glow made of a few samples at fixed distances shows
copies of the letters; weight the samples so the far ones count less (see `web/looks/neon-grid/glow.glsl`).

## Making a look with an AI assistant

You do not need to write GLSL yourself. In the Lyric Video tab, press **Make a look with AI…**: it shows a prompt with
everything an assistant (Claude, ChatGPT, Gemini, a local model) needs to make a look; **Copy the prompt** puts it on
the clipboard. Paste it and
say what you would like (or "free choice"). The prompt asks for the look as a zip file (ChatGPT and Claude make one
you can download); press **Add a look… (.zip)** and choose it. An assistant that cannot make files gives the files as
text: save them in a folder and zip it. If the studio refuses the look or switches it off, it says why: paste that
message back into the assistant.
The prompt is [web/look-prompt.md](../web/look-prompt.md); a test checks that it names everything the studio allows.

## Sharing and installing a look

- **Save as a zip:** in the Lyric Video tab, choose a look and press **Save “…” as a zip**. You get the look's folder as a zip:
  `look.json`, its `.glsl` files and a licence or readme text if there is one. That works for the studio's own looks
  too, so you can start your own from one of them.
- **Install:** press **Add a look… (.zip)** and choose the zip. The studio checks it like every look and says what is
  wrong if it cannot be used. A look you add is marked "yours" in the gallery and is kept in your library folder
  (`library/_looks/<name>/`), so it stays when the studio is updated. Adding a look with the same name again asks
  whether to replace it. **Remove “…”** takes one of your own looks away again (the videos you made with it stay).
- **Community looks:** **Browse community looks…** shows the looks people shared in
  [biniru-music-lab-looks](https://github.com/Biniruprojects/biniru-music-lab-looks); **Add** puts one in your gallery
  (checked against the list's sha256, then like every zip). **Share with the community…** (on a look of your own) saves
  the zip and opens that repository's form in your browser with the name, your name and the licence filled in; drag
  the zip in and submit. The rules are in its README: made by you, MIT, CC0 or CC-BY, no brand names or real people,
  and a folder and a name no other community look has (the window warns when one is taken; the repository's check
  then suggests a free name).
- **What a zip may hold:** `look.json`, `.glsl` files and a `LICENSE` or `README` (`.txt` or `.md`), at the top of the
  zip or in one folder; at most 32 files and 1 MB. Nothing else: no scripts, no pictures, no paths outside the folder.
  The folder's name becomes the look's name in the studio (lower case letters, digits and dashes), else the look's own
  name. A look cannot take the name of one of the studio's looks.

## When a look does not work

- The studio checks every look when the Lyric Video tab opens. A look that fails the check is listed under the gallery
  ("could not be used") with the reason.
- A shader that does not compile switches its look off for that visit, with the compiler's message.
- A shader that is too heavy can make the graphics card take back the drawing surface ("context lost"). The studio then
  switches the look off, says so, and goes on with Plain.
