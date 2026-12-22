// Tunnel Flight: at high speed (a drop) the picture is drawn out towards the middle, as if it goes to light speed; the
// bright parts always glow a little (16 samples on a spiral, weighted so the glow fades out smoothly; the same reach on
// the short side at 1080p and 4K).
vec3 post(vec2 uv, vec3 col) {
  float s = smoothstep(1.2, 2.8, u_speed);
  vec3 acc = col;
  for (int i = 1; i <= 10; i++) {
    float k = float(i) / 10.0;
    acc += scene(0.5 + (uv - 0.5) * (1.0 - 0.035 * s * k));  // light, so the words stay readable
  }
  vec3 blur = acc / 11.0;
  vec2 px = vec2(min(u_res.x, u_res.y) / 1080.0) / u_res;
  vec3 glow = vec3(0.0);
  float sum = 0.0;
  for (int i = 0; i < 16; i++) {
    float a = float(i) * 2.39996;
    float r = sqrt(float(i) + 0.5) * 4.0;
    float w = exp(-r * r / 250.0);
    glow += max(scene(uv + vec2(cos(a), sin(a)) * r * px) - 0.55, 0.0) * w;
    sum += w;
  }
  return mix(col, blur, s) + glow / sum * 1.3;
}
