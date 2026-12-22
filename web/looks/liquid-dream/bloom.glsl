// Liquid Dream: a soft glow around the bright parts (16 samples on a spiral, weighted so the glow fades out smoothly;
// the same reach on the short side at 1080p and 4K).
vec3 post(vec2 uv, vec3 col) {
  vec2 px = vec2(min(u_res.x, u_res.y) / 1080.0) / u_res;
  vec3 acc = vec3(0.0);
  float sum = 0.0;
  for (int i = 0; i < 16; i++) {
    float a = float(i) * 2.39996;
    float r = sqrt(float(i) + 0.5) * 6.0;
    float w = exp(-r * r / 500.0);
    acc += max(scene(uv + vec2(cos(a), sin(a)) * r * px) - 0.45, 0.0) * w;
    sum += w;
  }
  return col + acc / sum * 1.2;
}
