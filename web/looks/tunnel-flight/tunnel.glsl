// Tunnel Flight: flying through a tunnel of light rings. The rings run at you as fast as the music goes (u_travel), a
// kick lights them up, the far end of the tunnel wanders a little and glows, and at high speed (a drop, u_speed) the
// walls fill with streaks of light.

// a thin line at every whole number of x, about the same width on screen everywhere
float tf_line(float x, float w0) {
  float w = fwidth(x);
  float d = abs(fract(x + 0.5) - 0.5);
  return (1.0 - smoothstep(w0, w0 + w * 1.5 * min(u_res.x, u_res.y) / 1080.0, d)) * (1.0 - smoothstep(0.15, 0.45, w));
}

vec3 background(vec2 uv) {
  vec2 p = (uv - 0.5) * vec2(u_res.x / u_res.y, 1.0);
  vec2 bend = vec2(sin(u_travel * 0.21), cos(u_travel * 0.17)) * 0.05;
  vec2 q = p - bend * smoothstep(0.6, 0.0, length(p));
  float r = max(length(q), 1e-3);
  float a = atan(q.y, q.x) / 6.2832 + 0.5;
  float z = 0.25 / r;                     // depth
  float v = z * 2.5 + u_travel * 4.0;     // along the tunnel: the rings run at you
  float fog = 1.0 - smoothstep(1.5, 9.0, z);
  // the walls: panels that shift colour slowly
  vec3 wall = mix(u_pal[0], u_pal[1], 0.5 + 0.5 * sin(v * 0.45 + a * 12.566));
  vec3 col = wall * (0.35 + 0.65 * fog);
  // rings, and seams between 12 panels (the seam where the angle jumps reads the angle half a turn on)
  float ring = tf_line(v, 0.025);
  float a12 = a * 12.0, b12 = fract(a + 0.5) * 12.0;
  float seam = fwidth(a12) < fwidth(b12) ? tf_line(a12, 0.01) : tf_line(b12, 0.01);
  col += u_pal[3] * ring * fog * (0.6 + 1.3 * u_kick + 0.3 * u_bass);
  col += u_pal[1] * seam * fog * 0.6;
  // the light at the end (not too bright: the words come out of it)
  col += u_pal[2] * exp(-r * 9.0) * (0.3 + 0.3 * u_bass) + u_pal[3] * exp(-r * 3.0) * 0.1;
  // light speed: streaks on the walls (each angle has its own streak, the same every frame apart from its run)
  float s = smoothstep(1.3, 2.6, u_speed);
  if (s > 0.0) {
    float lane = floor(a * 220.0);
    float on = step(0.82, lv_hash(vec2(lane, 3.0)));
    float dash = smoothstep(0.0, 0.25, fract(v * 0.3 + lv_hash(vec2(lane, 7.0)))) * smoothstep(1.0, 0.6, fract(v * 0.3 + lv_hash(vec2(lane, 7.0))));
    // strong at the edges, faint in the middle where the words are
    col += mix(u_pal[2], u_pal[3], lv_hash(vec2(lane, 9.0))) * on * dash * s * smoothstep(0.12, 0.5, r) * 1.2;
  }
  return col;
}
