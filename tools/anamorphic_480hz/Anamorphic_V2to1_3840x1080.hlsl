//!MAGPIE EFFECT
//!VERSION 4
//!SORT_NAME Anamorphic_V2to1_3840x1080

// ============================================================================
// LG 32GS95UE Dual Mode (3840x1080 @ 480 Hz) — Vertical-Only 2:1 Anamorphic
//
// Physical geometry of 32GS95UE Dual Mode at 3840x1080 @ 480 Hz:
//   - Physical glass: 3840 x 2160 (16:9, square physical OLED pixels)
//   - Transport mode: 3840 independent RGB 4:4:4 columns x 1080 paired rows
//     (each logical pixel spans 1 physical column x 2 physical rows -> PAR = 0.5)
//
// Setup in Magpie v0.11+:
//   1. Set Windows desktop to 3840x1080 @ 480 Hz (Dual Mode active).
//   2. Run your game in Borderless/Windowed 3840x2160 (16:9), 3840x1600 (2.40:1),
//      or 3840x1080 (32:9).
//   3. In Magpie Scaling Modes, create a mode with ONLY this effect and set
//      Scaling Mode = "Fill" (confirm OUTPUT matches 3840x1080).
//   4. Select Color Space carefully:
//        0 = SDR (sRGB <-> Linear)
//        1 = HDR scRGB (Linear FP16, unclipped — standard Windows HDR desktop/WGC)
//        2 = HDR10 PQ (ST 2084 <-> Linear — true linear-light PQ filtering)
//
// Horizontal axis: 1:1 integer texel pass-through when INPUT_WIDTH == OUTPUT_WIDTH
//                  (zero horizontal blur, preserves all 3,840 RGB columns).
// Vertical axis:   Linear-light 2-Tap Box (default, zero ringing) or 4-Tap
//                  Lanczos2 [-1/16, +9/16, +9/16, -1/16] with optional local
//                  anti-ringing clamp.
// ============================================================================

//!PARAMETER
//!LABEL Vertical Filter (0=2-Tap Box, 1=4-Tap Lanczos2, 2=Nearest Even)
//!DEFAULT 0
//!MIN 0
//!MAX 2
//!STEP 1
int filterMode;

//!PARAMETER
//!LABEL Anti-Ringing Clamp for 4-Tap Lanczos2 (0=Off, 1=On)
//!DEFAULT 1
//!MIN 0
//!MAX 1
//!STEP 1
int antiRinging;

//!PARAMETER
//!LABEL Color Space (0=SDR sRGB, 1=HDR scRGB Linear Unclipped, 2=HDR10 PQ ST2084)
//!DEFAULT 0
//!MIN 0
//!MAX 2
//!STEP 1
int colorSpace;

//!PARAMETER
//!LABEL Aspect Mode (0=Auto Fill 16:9, 1=True-Black OLED Letterbox [2.40:1/32:9])
//!DEFAULT 0
//!MIN 0
//!MAX 1
//!STEP 1
int aspectMode;

//!PARAMETER
//!LABEL Show Geometry & 1-px Column Test Overlay (0=Off, 1=On)
//!DEFAULT 0
//!MIN 0
//!MAX 1
//!STEP 1
int showTestOverlay;

//!TEXTURE
Texture2D INPUT;

//!TEXTURE
Texture2D OUTPUT;

//!SAMPLER
//!FILTER LINEAR
//!ADDRESS CLAMP
SamplerState samLinear;

//!SAMPLER
//!FILTER POINT
//!ADDRESS CLAMP
SamplerState samPoint;

//!COMMON

// SMPTE ST 2084 (PQ) constants
static const float PQ_M1 = 0.1593017578125;      // 2610 / 16384
static const float PQ_M2 = 78.84375;             // 2523 / 32
static const float PQ_C1 = 0.8359375;            // 3424 / 4096
static const float PQ_C2 = 18.8515625;           // 2413 / 128
static const float PQ_C3 = 18.6875;              // 2392 / 128

float3 SrgbToLinear(float3 c) {
    c = saturate(c);
    float3 lo = c / 12.92;
    float3 hi = pow((c + 0.055) / 1.055, 2.4);
    return lerp(lo, hi, step(0.04045, c));
}

float3 LinearToSrgb(float3 c) {
    c = saturate(c);
    float3 lo = c * 12.92;
    float3 hi = 1.055 * pow(max(c, 1e-7), 1.0 / 2.4) - 0.055;
    return lerp(lo, hi, step(0.0031308, c));
}

float3 PqToLinear(float3 pq) {
    float3 p = pow(saturate(pq), 1.0 / PQ_M2);
    float3 num = max(p - PQ_C1, 0.0);
    float3 den = max(PQ_C2 - PQ_C3 * p, 1e-7);
    return pow(num / den, 1.0 / PQ_M1);
}

float3 LinearToPq(float3 lin) {
    float3 y = pow(saturate(lin), PQ_M1);
    float3 num = PQ_C1 + PQ_C2 * y;
    float3 den = 1.0 + PQ_C3 * y;
    return pow(saturate(num / den), PQ_M2);
}

float3 ToLinearWork(float3 c) {
    if (colorSpace == 0) {
        return SrgbToLinear(c);
    } else if (colorSpace == 1) {
        // scRGB FP16 is ALREADY linear light (1.0 = 80 nits, 12.5 = 1000 nits).
        // Do NOT saturate() — preserve full HDR highlight headroom!
        return c;
    } else {
        // HDR10 ST 2084 PQ -> normalized linear light [0..1] = [0..10000 nits]
        return PqToLinear(c);
    }
}

float3 FromLinearWork(float3 c) {
    if (colorSpace == 0) {
        return LinearToSrgb(c);
    } else if (colorSpace == 1) {
        // Unclipped scRGB linear output; clamp only negative ringing undershoot
        return max(c, 0.0);
    } else {
        // Linear [0..1] -> ST 2084 PQ
        return LinearToPq(c);
    }
}

float3 OverlayWhite() {
    if (colorSpace == 1) {
        return float3(2.5, 2.5, 2.5);       // ~200 nits in scRGB
    } else if (colorSpace == 2) {
        return float3(0.5807, 0.5807, 0.5807); // ~200 nits in ST 2084 PQ
    }
    return float3(1.0, 1.0, 1.0);
}

float3 OverlayCyan() {
    float3 w = OverlayWhite();
    return float3(0.0, w.g, w.b * 0.9);
}

//!PASS 1
//!DESC Vertical-Only 2:1 Anamorphic Downsample (1:1 Horizontal Lock)
//!STYLE PS
//!IN INPUT
//!OUT OUTPUT

float4 Pass1(float2 pos) {
    uint2 inSize = GetInputSize();
    uint2 outSize = GetOutputSize();

    // Exact integer destination pixel coordinate (0..outW-1, 0..outH-1)
    int2 outPx = int2(floor(pos * float2(outSize)));
    outPx = clamp(outPx, int2(0, 0), int2(outSize) - 1);

    // Optional live geometry & 1-px column test overlay
    if (showTestOverlay != 0) {
        if (outPx.x < 64 && outPx.y < 32) {
            float3 col = ((outPx.x & 1) == 0) ? OverlayWhite() : float3(0.0, 0.0, 0.0);
            return float4(col, 1.0);
        }
        float2 pDelta = float2(float(outPx.x) - 0.5 * float(outSize.x),
                               2.0 * (float(outPx.y) - 0.5 * float(outSize.y)));
        float r = length(pDelta);
        if (abs(r - 400.0) < 2.2 || abs(r - 200.0) < 2.2) {
            return float4(OverlayCyan(), 1.0);
        }
    }

    // Source Y mapping:
    // - aspectMode == 0 (Auto Fill 16:9): stretches input height across full outSize.y
    // - aspectMode == 1 (True-Black OLED Letterbox): preserves physical aspect ratio
    //   assuming 1x2 physical pixels (PAR = 0.5), scaling proportionally if inW != outW
    //   and clamping safely so targetRows never exceeds outSize.y.
    float srcYCenter;
    if (aspectMode == 1) {
        float hScale = float(outSize.x) / max(float(inSize.x), 1.0);
        float targetRows = min(float(outSize.y), round(float(inSize.y) * hScale * 0.5));
        float topPad = max(0.0, floor((float(outSize.y) - targetRows) * 0.5));
        float relY = float(outPx.y) - topPad;
        if (relY < 0.0 || relY >= targetRows) {
            return float4(0.0, 0.0, 0.0, 1.0); // True OLED pixel-off black bar
        }
        srcYCenter = (relY + 0.5) * (float(inSize.y) / max(targetRows, 1.0)) - 0.5;
    } else {
        srcYCenter = (float(outPx.y) + 0.5) * (float(inSize.y) / float(outSize.y)) - 0.5;
    }

    int maxX = int(inSize.x) - 1;
    int maxY = int(inSize.y) - 1;

    // Fast path: EXACT 1:1 horizontal integer lock (inW == outW) AND exact 2:1 vertical
    bool exactH = (inSize.x == outSize.x);
    bool exactV2 = (aspectMode == 1 && (inSize.y <= outSize.y * 2) && ((inSize.y & 1u) == 0u))
                || (aspectMode == 0 && (inSize.y == outSize.y * 2));

    if (exactH && exactV2) {
        int x = outPx.x;
        int y0 = int(floor(srcYCenter));
        int y1 = min(y0 + 1, maxY);

        if (filterMode == 2) {
            // Exact nearest even row (no color-space conversion)
            return INPUT.Load(int3(x, clamp(y0, 0, maxY), 0));
        }

        float3 c0 = ToLinearWork(INPUT.Load(int3(x, clamp(y0, 0, maxY), 0)).rgb);
        float3 c1 = ToLinearWork(INPUT.Load(int3(x, clamp(y1, 0, maxY), 0)).rgb);

        if (filterMode == 0) {
            // Exact 2-tap energy-conserving linear-light box filter (zero ringing)
            return float4(FromLinearWork(0.5 * (c0 + c1)), 1.0);
        } else {
            // 4-tap half-sample Lanczos2/Catmull-Rom [-1/16, +9/16, +9/16, -1/16]
            int ym1 = clamp(y0 - 1, 0, maxY);
            int yp2 = clamp(y0 + 2, 0, maxY);
            float3 cm1 = ToLinearWork(INPUT.Load(int3(x, ym1, 0)).rgb);
            float3 cp2 = ToLinearWork(INPUT.Load(int3(x, yp2, 0)).rgb);
            float3 res = (9.0 / 16.0) * (c0 + c1) - (1.0 / 16.0) * (cm1 + cp2);
            if (antiRinging != 0) {
                res = clamp(res, min(c0, c1), max(c0, c1));
            }
            return float4(FromLinearWork(res), 1.0);
        }
    }

    // General fallback (non-3840 width or non-exact-2:1 height):
    // Fetch horizontal linear-interpolated rows explicitly per integer source Y row
    // so vertical resampling stays in true linear light and honors all 3 filter modes.
    float u = exactH ? ((float(outPx.x) + 0.5) / float(inSize.x)) : pos.x;
    float invH = 1.0 / float(inSize.y);

    if (filterMode == 2) {
        int yNear = clamp(int(round(srcYCenter)), 0, maxY);
        float vNear = (float(yNear) + 0.5) * invH;
        return exactH
            ? INPUT.SampleLevel(samPoint, float2(u, vNear), 0)
            : INPUT.SampleLevel(samLinear, float2(u, vNear), 0);
    }

    int y0 = clamp(int(floor(srcYCenter)), 0, maxY);
    int y1 = clamp(y0 + 1, 0, maxY);
    float3 s0 = ToLinearWork(INPUT.SampleLevel(samLinear, float2(u, (float(y0) + 0.5) * invH), 0).rgb);
    float3 s1 = ToLinearWork(INPUT.SampleLevel(samLinear, float2(u, (float(y1) + 0.5) * invH), 0).rgb);

    if (filterMode == 0) {
        float t = saturate(srcYCenter - float(y0));
        return float4(FromLinearWork(lerp(s0, s1, t)), 1.0);
    } else {
        int ym1 = clamp(y0 - 1, 0, maxY);
        int yp2 = clamp(y0 + 2, 0, maxY);
        float3 sm1 = ToLinearWork(INPUT.SampleLevel(samLinear, float2(u, (float(ym1) + 0.5) * invH), 0).rgb);
        float3 sp2 = ToLinearWork(INPUT.SampleLevel(samLinear, float2(u, (float(yp2) + 0.5) * invH), 0).rgb);
        float3 res = (9.0 / 16.0) * (s0 + s1) - (1.0 / 16.0) * (sm1 + sp2);
        if (antiRinging != 0) {
            res = clamp(res, min(s0, s1), max(s0, s1));
        }
        return float4(FromLinearWork(res), 1.0);
    }
}
