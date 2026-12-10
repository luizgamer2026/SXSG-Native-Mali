#version 450
layout(push_constant) uniform PC {
    vec4 dst_ndc;    // x0, y0, x1, y1 in window NDC
    vec4 uv_rect;    // u0, v0, du, dv in [0..1] source coords
    vec4 src_params; // xy = src_size (w, h), zw = inv_src_size (1/w, 1/h)
    vec4 uv_clamp;   // min_u, min_v, max_u, max_v
    vec4 fsr_params; // x = sharp (0..1), y = mode (0=Off, 1=RCAS, 2=EASU+RCAS), z = rot (0, +1=90, -1=270), w = unused
} pc;
layout(location = 0) out vec2 v_uv;
void main() {
    const int corner[6] = int[6](0, 1, 2, 2, 1, 3);
    vec2 c = vec2(corner[gl_VertexIndex] & 1, corner[gl_VertexIndex] >> 1);
    vec2 ndc = mix(pc.dst_ndc.xy, pc.dst_ndc.zw, c);
    if (pc.fsr_params.z > 0.5) ndc = vec2(-ndc.y, ndc.x);
    else if (pc.fsr_params.z < -0.5) ndc = vec2(ndc.y, -ndc.x);
    gl_Position = vec4(ndc, 0.0, 1.0);
    v_uv = pc.uv_rect.xy + c * pc.uv_rect.zw;
}
