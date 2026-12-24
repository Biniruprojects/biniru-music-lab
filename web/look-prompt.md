You are going to design a "look" for the lyric videos of Biniru Music Lab, a free music studio that runs on the user's own PC. A look decides how a lyric video looks: the background, the letters, how the sung word lights up, how the picture moves. The studio draws it live on the graphics card from the song's timed lyrics and its sound, and checks every look before it uses it.

Invent something original that would look great in a music video. Ask me first if I have wishes (a mood, a genre, colours); if I say "free choice", pick yourself. Write all code yourself: never copy shaders from Shadertoy or anywhere else (their licences do not allow it).

A look is a folder with one look.json and one or more .glsl files. The folder name is the look's key: lower case letters, digits and dashes, at most 40 characters, not one of: plain, kinetic-type, particle-words, neon-grid, tunnel-flight, liquid-dream.

LOOK.JSON (every value is checked; anything outside these choices is refused)

{
  "format": 1,
  "name": "short name, at most 40 characters",
  "author": "the user's name (ask), at most 60 characters",
  "license": "MIT",
  "version": "1.0",
  "note": "one line: what it looks like",
  "palettes": {
    "verse":  ["#rrggbb", "#rrggbb", "#rrggbb", "#rrggbb"],
    "chorus": ["#rrggbb", "#rrggbb", "#rrggbb", "#rrggbb"]
  },
  "palette_by_style": [ { "match": ["synthwave", "outrun"], "verse": ["4 colours"], "chorus": ["4 colours"] } ],
  "palette_change": "glide",
  "bitrate": "normal",
  "layers": [ ... ]
}

- "license": "MIT", "CC0" or "CC-BY". The look must be free to use and share.
- Palette colours, in this order: background top, background bottom, text, accent. The chorus palette is used in [Chorus], [Hook], [Refrain] and [Drop] parts.
- "palette_by_style" is optional: up to 12 rules; the first rule whose words appear in the song's style text gives the palettes.
- "palette_change": "glide" (colours glide in 0.8 s) or "cut" (they jump at a new section).
- "bitrate": "normal", or "high" only for a very busy picture (thousands of particles, a liquid).

LAYERS, in exactly this order:
1. { "type": "background", "shader": "yourname.glsl" }   (exactly one)
2. optional: { "type": "particles", "count": 5000-80000, "trail": 0-1, "size": 0.5-2, "dust": 0-1, "flow": 0-2, "burst": 0-2, "ring": true or false }
3. { "type": "typography", ... }   (exactly one)
4. optional: { "type": "camera", "punch": 0-1, "breath": 0-1, "sway": 0-1, "tilt": -10 to 10, "tilt3d": 0-1 }
5. optional, at most two: { "type": "post", "shader": "yourname.glsl", "amount": 0-1 }

Typography settings (all optional):
- "style": "lines" (rows of words, centred) | "justified-stack" (every row as wide as the picture, short words become huge) | "particle-form" (the words are made of the particles; needs the particles layer) | "flyby" (lines fly at you out of the distance and past the camera) | "liquid-break" (words ripple as if under liquid, the sung word breaks through sharp)
- "font": "anton" (heavy, narrow) | "montserrat" (wide) | "nunito" (round) | "playfair" (serif)
- "upper": true or false; "size": 0.5-1.6; "chorus_scale": 1-1.4; "position": "center" | "low"
- "enter": "fade" | "rise" | "slam" | "cut"; "shadow": 0-1 (helps reading on a busy background)
- "stretch": 0-1 (long notes stretch the word sideways; justified-stack only)
- "fill": "flat" | "chrome" (a metal gradient, best with "upper": true); "warp": 0-1 (ripple strength, liquid-break)
- "upcoming", "sung", "active": { "color": 0-3 (a palette place), "alpha": 0-1, "glow": 0-1, "scale": 0.5-1.6 }: words still to come, words sung, the word being sung. "active" can also have "hold": 0.5-1.6 (the size the sung word keeps while it lasts; "scale" is its short pop).
- Keep "scale" of "upcoming" and "sung" at 1.0: every word scales around its own centre, so other values make neighbouring words overlap or leave gaps. Make the sung word stand out with colour, glow and the "active" pop.

The particles: free particles drift in a swirl; with "particle-form" they gather into the letters of every line and burst away when it leaves; "ring" = sparks circling the word being sung. The camera: punch = zoom on the kick drum, breath = zoom on the bass, sway = slow drift, tilt = degrees, tilt3d = a light turn in depth; it moves the words and the particles, not the background.

THE SHADERS (GLSL ES 3.00; the studio adds the version line, the inputs and main() itself)
A background file must define:   vec3 background(vec2 uv)          uv is 0..1, (0,0) is bottom left
A post file must define:         vec3 post(vec2 uv, vec3 col)       col = the picture so far at uv; scene(uv) reads it anywhere

A shader can read only these:
- float u_time: seconds into the song
- float u_bass, u_mid, u_high: loudness of the low, middle and high sounds now, about 0..1
- float u_kick: 1 on a kick drum, dying away in about 0.12 s
- float u_chorus: 0 in a verse, 1 in a chorus
- float u_progress: 0..1 through the song
- float u_speed: about 0.35 when quiet to 1.2 when loud, x1.5 in a chorus, x3 in a drop
- float u_travel: u_speed added up over time; move things with fract(z + u_travel) and they go faster when the music does
- vec2 u_res: the size of the picture in pixels
- vec3 u_pal[4]: the palette now
- float lv_hash(vec2 p): a random number 0..1 for a position (the same every frame)
- post layers only: vec3 scene(vec2 uv) and float u_amount

Not allowed (the look is refused): #version, #extension, #pragma, #include, #line, declaring your own uniform, out, or main(). #define and your own helper functions are fine. At most 16 KB per file. File names: lower case letters, digits, dashes, like background.glsl. "active", "filter", "sample", "input" and "output" are reserved words in GLSL: do not use them as names.

RULES FOR A GOOD RESULT
- The lyrics sit in the middle: about the middle 60 % of the width and 30 % of the height. Keep that area calm and dark enough to read the text (fade busy things there, or add "shadow").
- Noise must not change every frame: use lv_hash on positions only, never on time. Noise that moves makes the video file huge and blocky.
- Make every size follow the short side of the picture: multiply pixel sizes by min(u_res.x, u_res.y) / 1080.0, so 16:9, 9:16, 1:1, 1080p and 4K look the same.
- When you divide the picture into a grid (stars, tiles), make the cells square: scale x and y by the same number of pixels, and draw a small shape inside each cell (a dot at a random spot), not the whole cell.
- It renders at 30 frames a second up to 4K: avoid more than about 50 loop steps per pixel.
- Use fwidth() for smooth edges on thin lines.

ANSWER
Pack the look in a zip file I can download, if you can make files (ChatGPT and Claude can):
- One folder with the folder name. In it: look.json, every .glsl file that look.json names, and LICENSE.txt with the licence text. No other files and no folders inside it.
- Zip that folder with normal zip compression, and give the zip the folder name, like my-look.zip. It stays far under 1 MB.
- Give me the zip as a download, and also show every file in its own code block, so I can read what is in it.
Then tell me: in Biniru Music Lab, close the "Make a look with AI" window, click ⋯ at a song › "Make a lyric video…", press "Add a look… (.zip)" and choose the zip from your Downloads folder.

If you cannot make files: give the folder name, then every file complete, each in its own code block with its file name above it. Then tell me how to install it:
1. Make a folder with that name and save each file in it (in Notepad: "Save as", type the exact name, "Save as type": All files, encoding UTF-8).
2. Right-click the folder: "Compress to ZIP file".
3. In Biniru Music Lab: click ⋯ at a song › "Make a lyric video…", press "Add a look… (.zip)" and choose the zip.

If the studio says the look cannot be added, or switches it off, I will paste its message here: then fix the files and give me the whole look again, as a new zip (or the changed files in full).
