// Liquid Dream: a slow liquid of colours, made by warping a noise field through itself twice (domain warping). The bass
// stirs it harder; thin oily sheens shine where the liquid folds.
float ld_noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(lv_hash(i), lv_hash(i + vec2(1.0, 0.0)), f.x),
             mix(lv_hash(i + vec2(0.0, 1.0)), lv_hash(i + vec2(1.0, 1.0)), f.x), f.y);
}
float ld_fbm(vec2 p) {
  float s = 0.0, a = 0.5;
  mat2 turn = mat2(0.8, 0.6, -0.6, 0.8);
  for (int k = 0; k < 5; k++) { s += a * ld_noise(p); p = turn * p * 2.02; a *= 0.5; }
  return s;
}
vec3 background(vec2 uv) {
  vec2 p = (uv - 0.5) * vec2(u_res.x / u_res.y, 1.0) * 2.2;
  float t = u_time * 0.05;
  vec2 q = vec2(ld_fbm(p + vec2(0.0, t)), ld_fbm(p + vec2(5.2, 1.3) - t));
  vec2 r = vec2(ld_fbm(p + 3.0 * q + vec2(1.7, 9.2) + t * 1.3), ld_fbm(p + 3.0 * q + vec2(8.3, 2.8) - t));
  float f = ld_fbm(p + (3.0 + 1.2 * u_bass) * r);
  vec3 c = mix(u_pal[0], u_pal[1], smoothstep(0.25, 0.8, f));
  c = mix(c, u_pal[3] * 0.85, smoothstep(0.55, 1.05, length(q)) * 0.55);
  c = mix(c, u_pal[2] * 0.6, smoothstep(0.62, 0.95, r.x) * 0.35);
  float sheen = pow(1.0 - abs(f - 0.5) * 2.0, 10.0);
  c += (0.5 + 0.5 * cos(6.2832 * (f * 2.0 + vec3(0.0, 0.33, 0.67) + t * 2.0))) * sheen * 0.22;
  return c * (0.85 + 0.25 * u_mid);
}
