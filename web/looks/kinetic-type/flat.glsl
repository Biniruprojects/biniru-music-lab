// Kinetic Type: a flat background in the palette's two background colours, a wide band across it that turns the other
// way in the chorus, and a small flash on the kick. Flat colours keep the letters in front (and the video small).
vec3 background(vec2 uv) {
  vec2 p = (uv - 0.5) * vec2(u_res.x / u_res.y, 1.0);
  float dir = u_chorus > 0.5 ? -1.0 : 1.0;
  float d = abs(p.y + dir * p.x * 0.38 + 0.04) - 0.17;
  float band = 1.0 - smoothstep(-fwidth(d), fwidth(d), d);
  vec3 c = mix(u_pal[0], u_pal[1], band);
  return mix(c, u_pal[3], u_kick * 0.05);
}
