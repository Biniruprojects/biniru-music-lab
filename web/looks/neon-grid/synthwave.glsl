// Neon Grid: a synthwave night. A sky that darkens upward with a few still stars, a sun with bands cut out of its lower
// half, a row of mountains in front of it, and a grid floor that runs towards you (u_travel: faster when the song is
// louder). The kick makes the grid flare; the chorus makes the sun flash.

// a thin line at every whole number of x, about the same width on screen everywhere (and at 1080p and 4K)
float ng_line(float x) {
  float w = fwidth(x);
  float d = abs(fract(x + 0.5) - 0.5) / max(w * min(u_res.x, u_res.y) / 1080.0, 1e-5);
  return (1.0 - smoothstep(0.7, 1.9, d)) * (1.0 - smoothstep(0.12, 0.45, w));  // gone where the lines crowd
}

vec3 background(vec2 uv) {
  float asp = u_res.x / u_res.y;
  vec2 p = vec2((uv.x - 0.5) * asp, uv.y);  // y: 0 at the bottom, 1 at the top
  float hz = 0.40;                          // the horizon
  float kick = u_kick;
  vec3 col;
  if (p.y >= hz) {
    float h = (p.y - hz) / (1.0 - hz);
    col = mix(u_pal[1], u_pal[0], pow(h, 0.55));
    // still stars (the same every frame: noise that moves costs the video encoder its bits)
    vec2 cell = floor(uv * u_res / max(2.0, 2.0 * min(u_res.x, u_res.y) / 1080.0));
    col += vec3(0.8, 0.85, 1.0) * step(0.9975, lv_hash(cell)) * smoothstep(0.15, 0.6, h) * 0.8;
    // the sun
    vec2 sc = vec2(0.0, hz + 0.19);
    float R = 0.21;
    float r = length(p - sc);
    float y = (p.y - sc.y) / R;  // -1 at its bottom, 1 at its top
    float edge = fwidth(r) * 1.5;
    float sun = 1.0 - smoothstep(R - edge, R + edge, r);
    float band = fract((p.y - u_time * 0.015) * 24.0);
    float cut = step(band, mix(0.0, 0.6, smoothstep(0.2, -0.95, y))) * step(y, 0.2);
    sun *= 1.0 - cut;
    vec3 sunCol = mix(u_pal[3], vec3(1.0, 0.86, 0.32), smoothstep(-0.8, 0.85, y));
    float flash = u_chorus * (0.2 + 0.4 * u_bass) + 0.12 * kick;
    col = mix(col, sunCol * (1.0 + flash), sun);
    col += sunCol * 0.22 * exp(-max(r - R, 0.0) * 8.0) * (1.0 - sun) * (0.8 + flash);
    // mountains in front of the sun, darker towards the middle
    float m = hz + 0.035 + 0.06 * (0.5 + 0.5 * sin(p.x * 6.0 + 1.3)) * (0.6 + 0.4 * sin(p.x * 17.0 + 0.4))
              * smoothstep(0.08, 0.9, abs(p.x));
    float me = fwidth(p.y) * 1.5;
    float mount = 1.0 - smoothstep(m - me, m + me, p.y);
    col = mix(col, u_pal[0] * 0.7, mount);
    col += u_pal[3] * 0.6 * exp(-abs(p.y - m) * 400.0) * smoothstep(0.08, 0.5, abs(p.x));  // their rim of light
  } else {
    // the floor: lines along the depth and across it; the ones across run towards you
    float d = hz - p.y;
    float z = 0.32 / max(d, 1e-3);
    float across = ng_line(z * 0.9 + u_travel * 1.4);
    float along = ng_line(p.x * z * 1.6);
    float near = smoothstep(0.0, 0.06, d);
    vec3 floorCol = mix(u_pal[1] * 0.35, u_pal[0], smoothstep(0.0, 0.35, d));
    float glow = max(across, along) * near * (0.75 + 1.4 * kick + 0.3 * u_bass);
    col = floorCol + u_pal[3] * glow;
  }
  // the horizon: a band of light
  col += u_pal[3] * 0.5 * exp(-abs(p.y - hz) * 90.0) * (0.8 + 0.6 * u_bass);
  return col;
}
