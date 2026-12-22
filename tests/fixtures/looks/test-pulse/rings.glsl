// Test look: rings that move outwards and pulse on the kick. CC0.
#define RINGS 9.0
vec3 background(vec2 uv) {
  vec2 p = (uv - 0.5) * vec2(u_res.x / u_res.y, 1.0);
  float r = length(p);
  float wave = 0.5 + 0.5 * sin(r * RINGS * 6.2832 - u_time * 2.0 - u_bass * 3.0);
  vec3 c = mix(u_pal[0], u_pal[1], wave * (0.5 + 0.5 * u_mid));
  c += u_pal[3] * u_kick * 0.25 * smoothstep(0.6, 0.0, r);
  c += u_pal[1] * u_high * 0.1;
  return c * (1.0 - 0.5 * r);
}
