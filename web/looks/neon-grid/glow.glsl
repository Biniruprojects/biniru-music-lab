// Neon Grid: the bright parts glow out into the picture (16 samples on a spiral around each point, weighted so the glow
// fades out smoothly; the same reach on the short side at 1080p and 4K), and the corners darken a little.
vec3 post(vec2 uv, vec3 col) {
  vec2 px = vec2(min(u_res.x, u_res.y) / 1080.0) / u_res;
  vec3 acc = vec3(0.0);
  float sum = 0.0;
  for (int i = 0; i < 16; i++) {
    float a = float(i) * 2.39996;
    float r = sqrt(float(i) + 0.5) * 4.5;
    float w = exp(-r * r / 300.0);
    acc += max(scene(uv + vec2(cos(a), sin(a)) * r * px) - 0.5, 0.0) * w;
    sum += w;
  }
  vec2 v = uv - 0.5;
  return (col + acc / sum * 1.5) * (1.0 - 0.35 * dot(v, v));
}
