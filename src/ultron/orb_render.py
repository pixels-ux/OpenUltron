"""Shared orb and edge-handle renderers for the Windows and macOS desktop apps.

This module is light: heavy imports (numpy, Pillow) happen inside the render
functions, so macOS can import it without any desktop-only dependencies.
"""

from __future__ import annotations

ORB_COLORS = {
    "idle": (255, 40, 30),
    "follow": (255, 90, 40),
    "hearing": (255, 70, 50),
    "thinking": (255, 150, 30),
    "speaking": (255, 30, 20),
    "paused": (110, 110, 110),
    "error": (180, 0, 200),
    "starting": (110, 110, 110),
}

ORB_ACTIVE = ("hearing", "thinking", "speaking", "follow")

# Each power mode has its own orb colour: performance = red/orange,
# balanced = blue/cyan, battery saver = green.
POWER_COLORS = {
    "performance": dict(ORB_COLORS),
    "balanced": {
        "idle": (40, 150, 255),
        "follow": (70, 185, 255),
        "hearing": (60, 215, 255),
        "thinking": (120, 175, 255),
        "speaking": (30, 125, 255),
        "paused": (110, 110, 110),
        "error": (180, 0, 200),
        "starting": (110, 110, 110),
    },
    "saver": {
        "idle": (40, 210, 120),
        "follow": (80, 230, 140),
        "hearing": (40, 245, 160),
        "thinking": (130, 225, 110),
        "speaking": (30, 200, 90),
        "paused": (110, 110, 110),
        "error": (180, 0, 200),
        "starting": (110, 110, 110),
    },
}

# "White orb" mode: soft white at the same visual brightness as the colour orbs.
WHITE_COLORS = {
    "idle": (165, 165, 165),
    "follow": (180, 180, 180),
    "hearing": (185, 185, 185),
    "thinking": (170, 170, 170),
    "speaking": (180, 180, 180),
    "paused": (120, 120, 120),
    "error": (190, 170, 170),
    "starting": (150, 150, 150),
}

EDGE_SIZE = 46
EDGE_SLIVER = 12
ORB_FADE_S = 0.55


def colors_for_mode(mode: str, white: bool = False) -> dict[str, tuple[int, int, int]]:
    if white:
        return WHITE_COLORS
    return POWER_COLORS.get(str(mode), POWER_COLORS["balanced"])


def orb_frames(rgb, size: int = 96, n: int = 48, active: bool = False):
    """Sleek glass orb: a translucent sphere with a thin light rim, a glowing core
    and soft aurora ribbons turning inside. Pre-rendered as a seamless loop.
    """
    import numpy as np
    from PIL import Image

    big = size * 3
    yy, xx = np.mgrid[0:big, 0:big].astype(np.float32)
    nx = (xx - (big - 1) / 2) / (big / 2)
    ny = (yy - (big - 1) / 2) / (big / 2)
    r = np.sqrt(nx * nx + ny * ny)
    ang = np.arctan2(ny, nx)
    col = np.array(rgb, np.float32) / 255.0
    frames = []
    for i in range(n):
        th = 2 * np.pi * i / n
        R = 0.80 * (1 + 0.012 * np.sin(th) + (0.025 * np.sin(2 * th) if active else 0))
        inside = np.clip((R - r) / 0.018, 0.0, 1.0)
        # soft coloured halo outside the glass edge
        halo = np.exp(-np.maximum(r - R, 0) / 0.085) * (1 - inside)
        # layered aurora ribbons turning inside the sphere
        speed = 2 if active else 1
        a1 = 0.5 + 0.5 * np.sin(3 * ang + speed * th + 4.2 * r)
        a2 = 0.5 + 0.5 * np.sin(2 * ang - speed * th - 3.1 * r + 1.7)
        aurora = np.clip(a1 * 0.65 + a2 * 0.55, 0, 1)
        aurora *= np.clip(1.15 - r / R, 0, 1) ** 0.5
        # thin bright rim where the glass ends
        rim = np.exp(-(((r - R) / 0.035) ** 2)) * (0.72 + 0.28 * np.sin(2 * ang + th))
        # bright core that breathes
        core_r = 0.18 + 0.045 * np.sin(2 * th) + (0.06 if active else 0)
        core = np.exp(-((r / core_r) ** 2))
        spec = np.exp(-(((nx + 0.28) ** 2 + (ny + 0.34) ** 2) / 0.035)) * 0.35
        glow = (aurora * 0.62 + core * (0.70 if active else 0.55)) * inside
        fill = np.clip(1 - (r / R) ** 2, 0, 1) * inside
        tint = col * (0.28 + 1.15 * glow + 0.22 * fill)[..., None]
        bright = (rim * 0.75 + core * 0.40 + spec * 0.45)[..., None]
        rgb_out = tint + bright + col * (halo * 0.50)[..., None]
        body_alpha = inside * (0.16 + 0.62 * glow) * 0.85
        alpha = np.clip(body_alpha + rim * 0.62 + halo * 0.30, 0, 1)
        arr = np.empty((big, big, 4), np.uint8)
        arr[..., :3] = (np.clip(rgb_out, 0, 1) * 255).astype(np.uint8)
        arr[..., 3] = (alpha * 255).astype(np.uint8)
        frames.append(Image.fromarray(arr, "RGBA").resize((size, size), Image.LANCZOS))
    return frames


def edge_frames(rgb, size: int = EDGE_SIZE, n: int = 28, active: bool = False):
    """Small edge handle: a dark glass disc with a coloured rim and a glowing
    chevron. It sits at the screen edge while the floating orb is hidden, like a
    phone's edge handle, and slides out on hover.
    """
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    big = size * 4
    c = big / 2
    R = big * 0.34
    col = tuple(int(v) for v in rgb)
    hot = tuple(min(255, int(v * 0.55 + 120)) for v in rgb)
    frames = []
    for i in range(n):
        th = 2 * np.pi * i / n
        speed = 2 if active else 1
        breathe = 0.5 + 0.5 * np.sin(speed * th)
        rr = R * (1 + 0.03 * breathe + (0.04 if active else 0))
        img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        halo = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ImageDraw.Draw(halo).ellipse(
            (c - rr * 1.05, c - rr * 1.05, c + rr * 1.05, c + rr * 1.05),
            fill=col + (int(90 + 70 * breathe),),
        )
        img = Image.alpha_composite(
            img, halo.filter(ImageFilter.GaussianBlur(big * 0.09))
        )
        body = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ImageDraw.Draw(body).ellipse(
            (c - rr, c - rr, c + rr, c + rr), fill=(14, 8, 10, 225)
        )
        img = Image.alpha_composite(img, body)
        rim = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ImageDraw.Draw(rim).ellipse(
            (c - rr, c - rr, c + rr, c + rr),
            outline=col + (int(190 + 55 * breathe),),
            width=max(2, round(big * 0.035)),
        )
        img = Image.alpha_composite(img, rim)
        inner = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ir = rr * 0.62
        ImageDraw.Draw(inner).ellipse(
            (c - ir, c - ir, c + ir, c + ir),
            outline=hot + (int(80 + 80 * breathe),),
            width=max(2, round(big * 0.025)),
        )
        img = Image.alpha_composite(
            img, inner.filter(ImageFilter.GaussianBlur(big * 0.02))
        )
        ch = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        dc = ImageDraw.Draw(ch)
        w = max(2, round(big * 0.045))
        off = big * 0.015 * np.sin(speed * th)
        cx0 = c + big * 0.035 + off
        dc.line(
            [
                (cx0, c - big * 0.12),
                (cx0 - big * 0.10, c),
                (cx0, c + big * 0.12),
            ],
            fill=(255, 240, 232, 240),
            width=w,
            joint="curve",
        )
        img = Image.alpha_composite(
            img, ch.filter(ImageFilter.GaussianBlur(big * 0.004))
        )
        frames.append(img.resize((size, size), Image.LANCZOS))
    return frames
