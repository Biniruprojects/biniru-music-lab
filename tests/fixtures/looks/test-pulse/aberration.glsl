// Test look: the colours shift apart a little on the kick (chromatic aberration). CC0.
vec3 post(vec2 uv, vec3 col) {
  vec2 d = (uv - 0.5) * (0.004 + 0.012 * u_kick);
  return vec3(scene(uv + d).r, col.g, scene(uv - d).b);
}
