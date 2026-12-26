// ============================================================================
// LG 32GS95UE Dual Mode (3840x1080 @ 480 Hz) — ReShade Companion Shader
//
// Features:
//   1. True 32:9 -> Centered OLED Black-Bar Mode (Mode = 1):
//      For games rendering native 32:9 onto a 3840x1080 framebuffer (which looks
//      2x vertically stretched on 32GS95UE Dual Mode's paired-row glass), this
//      compresses 1080 rows -> 540 centered logical rows (= 1080 physical rows)
//      in linear light while preserving ALL 3,840 horizontal columns 1:1.
//      (Only use Mode 1 when active display resolution is 3840x1080 Dual Mode!)
//   2. Explicit SDR sRGB / HDR scRGB Linear (Unclipped) / HDR10 PQ (ST 2084)
//      color-space handling + optional local anti-ringing clamp for 4-tap filter.
//   3. Live In-Game Geometry & 1-px Column Test Overlay.
//
// Drop into your game's `reshade-shaders\Shaders\` directory.
// ============================================================================

#include "ReShade.fxh"

uniform int iAnamorphicMode <
    ui_type = "combo";
    ui_label = "Anamorphic Vertical Mode";
    ui_items = "Pass-Through (Game Already Uses 16:9 Aspect/FOV)\0True 32:9 Letterbox (2:1 Vertical Squash + OLED Black Bars)\0";
    ui_tooltip = "Use Mode 0 for games with forced 16:9 aspect ratio.\nUse Mode 1 ONLY on 3840x1080 Dual Mode for games locked to 32:9 to eliminate 2x vertical stretch.";
> = 0;

uniform int iVerticalFilter <
    ui_type = "combo";
    ui_label = "Vertical Downsample Filter (Mode 1)";
    ui_items = "Two-Tap Linear-Light Box (Zero Ringing)\0Four-Tap Lanczos2 (Crisper Detail)\0Nearest Even Row\0";
> = 0;

uniform bool bAntiRinging <
    ui_label = "Anti-Ringing Clamp (Four-Tap Lanczos2)";
    ui_tooltip = "Clamps 4-tap output to [min(c0,c1), max(c0,c1)] in linear light to prevent edge halos.";
> = true;

uniform int iColorSpace <
    ui_type = "combo";
    ui_label = "Color Space";
    ui_items = "SDR sRGB (Linear-Light)\0HDR scRGB (FP16 Linear, Unclipped)\0HDR10 PQ (ST 2084 Linear-Light)\0";
    ui_tooltip = "Match your game/Windows swapchain format: sRGB for SDR, scRGB for FP16 linear HDR, PQ for 10-bit HDR10.";
> = 0;

uniform bool bShowCalibrationOverlay <
    ui_label = "Show Round-Circle & 1-px Column Test Overlay";
    ui_tooltip = "Draws a physically round circle (rx = 2*ry) and top-left 1-px vertical B/W bars.";
> = false;

static const float ANAM_PQ_M1 = 0.1593017578125;
static const float ANAM_PQ_M2 = 78.84375;
static const float ANAM_PQ_C1 = 0.8359375;
static const float ANAM_PQ_C2 = 18.8515625;
static const float ANAM_PQ_C3 = 18.6875;

float3 Anam_SrgbToLinear(float3 c) {
    c = saturate(c);
    float3 lo = c / 12.92;
    float3 hi = pow((c + 0.055) / 1.055, 2.4);
    return lerp(lo, hi, step(0.04045, c));
}

float3 Anam_LinearToSrgb(float3 c) {
    c = saturate(c);
    float3 lo = c * 12.92;
    float3 hi = 1.055 * pow(max(c, 1e-7), 1.0 / 2.4) - 0.055;
    return lerp(lo, hi, step(0.0031308, c));
}

float3 Anam_PqToLinear(float3 pq) {
    float3 p = pow(saturate(pq), 1.0 / ANAM_PQ_M2);
    float3 num = max(p - ANAM_PQ_C1, 0.0);
    float3 den = max(ANAM_PQ_C2 - ANAM_PQ_C3 * p, 1e-7);
    return pow(num / den, 1.0 / ANAM_PQ_M1);
}

float3 Anam_LinearToPq(float3 lin) {
    float3 y = pow(saturate(lin), ANAM_PQ_M1);
    float3 num = ANAM_PQ_C1 + ANAM_PQ_C2 * y;
    float3 den = 1.0 + ANAM_PQ_C3 * y;
    return pow(saturate(num / den), ANAM_PQ_M2);
}

float3 Anam_ToLinearWork(float3 c) {
    if (iColorSpace == 0) {
        return Anam_SrgbToLinear(c);
    } else if (iColorSpace == 1) {
        // scRGB FP16 is already linear; preserve values > 1.0 (above 80 nits)
        return c;
    } else {
        return Anam_PqToLinear(c);
    }
}

float3 Anam_FromLinearWork(float3 c) {
    if (iColorSpace == 0) {
        return Anam_LinearToSrgb(c);
    } else if (iColorSpace == 1) {
        return max(c, 0.0);
    } else {
        return Anam_LinearToPq(c);
    }
}

float3 Anam_OverlayWhite() {
    if (iColorSpace == 1) {
        return float3(2.5, 2.5, 2.5);
    } else if (iColorSpace == 2) {
        return float3(0.5807, 0.5807, 0.5807);
    }
    return float3(1.0, 1.0, 1.0);
}

float4 FetchPixel(int x, int y) {
    int cx = clamp(x, 0, BUFFER_WIDTH - 1);
    int cy = clamp(y, 0, BUFFER_HEIGHT - 1);
    return tex2Dfetch(ReShade::BackBuffer, int2(cx, cy));
}

float4 PS_Anamorphic3840x1080(float4 vpos : SV_Position, float2 texcoord : TEXCOORD) : SV_Target {
    int2 px = int2(vpos.xy);
    float4 outPixel;

    if (iAnamorphicMode == 0) {
        // Exact 1:1 RGBA pass-through (preserves RGB and original alpha)
        outPixel = FetchPixel(px.x, px.y);
    } else {
        // Mode 1: Compress full BUFFER_HEIGHT (1080) -> centered BUFFER_HEIGHT/2 (540)
        // logical rows (= 1080 physical OLED rows = exact undistorted 32:9 on Dual Mode).
        int halfH = BUFFER_HEIGHT / 2;
        int topPad = (BUFFER_HEIGHT - halfH) / 2;
        int relY = px.y - topPad;

        if (relY < 0 || relY >= halfH) {
            outPixel = float4(0.0, 0.0, 0.0, 1.0); // True OLED black bar
        } else {
            int y0 = relY * 2;
            if (iVerticalFilter == 2) {
                outPixel = FetchPixel(px.x, y0);
            } else if (iVerticalFilter == 0) {
                float3 c0 = Anam_ToLinearWork(FetchPixel(px.x, y0).rgb);
                float3 c1 = Anam_ToLinearWork(FetchPixel(px.x, y0 + 1).rgb);
                outPixel = float4(Anam_FromLinearWork(0.5 * (c0 + c1)), 1.0);
            } else {
                float3 cm1 = Anam_ToLinearWork(FetchPixel(px.x, y0 - 1).rgb);
                float3 c0  = Anam_ToLinearWork(FetchPixel(px.x, y0).rgb);
                float3 c1  = Anam_ToLinearWork(FetchPixel(px.x, y0 + 1).rgb);
                float3 cp2 = Anam_ToLinearWork(FetchPixel(px.x, y0 + 2).rgb);
                float3 res = (9.0 / 16.0) * (c0 + c1) - (1.0 / 16.0) * (cm1 + cp2);
                if (bAntiRinging) {
                    res = clamp(res, min(c0, c1), max(c0, c1));
                }
                outPixel = float4(Anam_FromLinearWork(res), 1.0);
            }
        }
    }

    if (bShowCalibrationOverlay) {
        if (px.x < 64 && px.y < 32) {
            float3 col = ((px.x & 1) == 0) ? Anam_OverlayWhite() : float3(0.0, 0.0, 0.0);
            return float4(col, 1.0);
        }
        float2 pDelta = float2(float(px.x) - 0.5 * float(BUFFER_WIDTH),
                               2.0 * (float(px.y) - 0.5 * float(BUFFER_HEIGHT)));
        float r = length(pDelta);
        if (abs(r - 400.0) < 2.2 || abs(r - 200.0) < 2.2) {
            float3 w = Anam_OverlayWhite();
            return float4(0.0, w.g, w.b * 0.9, 1.0);
        }
    }

    return outPixel;
}

technique Anamorphic_3840x1080_480Hz <
    ui_label = "LG 32GS95UE: 3840x1080 @ 480Hz Anamorphic Helper";
> {
    pass {
        VertexShader = PostProcessVS;
        PixelShader = PS_Anamorphic3840x1080;
    }
}
