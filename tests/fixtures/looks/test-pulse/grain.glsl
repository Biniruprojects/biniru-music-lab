// Test look: film grain (the same in every frame, so the video stays small). CC0.
vec3 post(vec2 uv, vec3 col) {
  float g = lv_hash(floor(uv * u_res / 2.0)) - 0.5;
  return col + g * 0.08;
}
