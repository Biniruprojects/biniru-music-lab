// Plain: a calm gradient between the palette's two background colours that drifts slowly, a soft light in the
// middle that breathes with the bass, and a vignette. Biniru Projects, MIT.
vec3 background(vec2 uv) {
  vec2 p = (uv - 0.5) * vec2(u_res.x / u_res.y, 1.0);
  float g = smoothstep(-0.1, 1.1, uv.y + 0.06 * sin(u_time * 0.21 + p.x * 2.3) + 0.04 * sin(u_time * 0.13 - p.y * 3.1));
  vec3 col = mix(u_pal[1], u_pal[0], g);
  col += u_pal[1] * exp(-dot(p, p) * 2.4) * (0.10 + 0.16 * u_bass);
  col *= 1.0 - 0.32 * dot(p, p);
  return col;
}
