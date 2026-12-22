// Kinetic Type: a fine paper grain that stays where it is (grain that changes every frame costs the encoder its bits).
// The same grain size at 1080p and 4K (measured on the short side, so 9:16 gets the same grain as 16:9).
vec3 post(vec2 uv, vec3 col) {
  float g = lv_hash(floor(uv * u_res / max(1.0, min(u_res.x, u_res.y) / 1080.0))) - 0.5;
  return col + g * 0.035;
}
