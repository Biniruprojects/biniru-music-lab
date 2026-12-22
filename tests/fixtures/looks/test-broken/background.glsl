// Test look: a typing error (no semicolon, an unknown name), so it does not compile.
vec3 background(vec2 uv) {
  vec3 c = vec3(uv, 0.5)
  return c * nothing_here;
}
