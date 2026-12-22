// Particle Words: a slow nebula with light rays that swell with the bass (the background of the test of 20 Dec 2026).
float pw_noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(lv_hash(i), lv_hash(i + vec2(1.0, 0.0)), f.x),
             mix(lv_hash(i + vec2(0.0, 1.0)), lv_hash(i + vec2(1.0, 1.0)), f.x), f.y);
}
float pw_fbm(vec2 p) {
  float s = 0.0, a = 0.5;
  for (int k = 0; k < 5; k++) { s += a * pw_noise(p); p *= 2.03; a *= 0.5; }
  return s;
}
vec3 background(vec2 uv) {
  vec2 p = (uv - 0.5) * vec2(u_res.x / u_res.y, 1.0);
  float t = u_time;
  float neb = pw_fbm(p * 2.2 + vec2(t * 0.03, -t * 0.02) + pw_fbm(p * 1.3 - t * 0.02));
  float vig = smoothstep(1.1, 0.2, length(p));
  float ang = atan(p.y, p.x), r = length(p);
  // the wobble of the rays reads the angle as a point on a circle, so there is no seam where the angle jumps
  float wob = pw_fbm(vec2(cos(ang), sin(ang)) * 2.0 + t * 0.2);
  float rays = pow(0.5 + 0.5 * sin(ang * 9.0 + t * 0.4 + 3.0 * wob), 6.0) * smoothstep(0.9, 0.05, r);
  return mix(u_pal[0], u_pal[1] * 1.6, neb * (0.8 + 0.7 * u_bass)) * vig + u_pal[1] * rays * (0.15 + 0.6 * u_bass);
}
