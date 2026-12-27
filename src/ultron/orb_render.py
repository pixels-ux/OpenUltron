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
    "idle": (133, 133, 133),
    "follow": (146, 146, 146),
    "hearing": (150, 150, 150),
    "thinking": (138, 138, 138),
    "speaking": (148, 148, 148),
    "paused": (97, 97, 97),
    "error": (152, 138, 138),
    "starting": (120, 120, 120),
}

EDGE_SIZE = 46
EDGE_SLIVER = 12
ORB_FADE_S = 0.55

# Same accent palette as the shared web orb (frontend/src/components/Orb.tsx).
ACCENTS = {
    "ultron": ("Ultron red", (255, 42, 31)),
    "neon": ("Neon blue", (47, 155, 255)),
    "arc": ("Arc cyan", (62, 230, 255)),
    "crimson": ("Crimson", (255, 77, 94)),
    "gold": ("Gold", (255, 194, 71)),
    "emerald": ("Emerald", (61, 255, 168)),
    "violet": ("Violet", (179, 136, 255)),
}
ACCENT_LABELS = {"power": "Power mode"}
ACCENT_LABELS.update({key: label for key, (label, _rgb) in ACCENTS.items()})
ORB_MODES = ("neural", "classic")
ORB_MODE_LABELS = {"neural": "Neural orb", "classic": "Classic orb"}
ORB_POSITIONS = (
    "top-right",
    "top-left",
    "bottom-right",
    "bottom-left",
    "center",
    "free",
)
ORB_POSITION_LABELS = {
    "top-right": "Top right",
    "top-left": "Top left",
    "bottom-right": "Bottom right",
    "bottom-left": "Bottom left",
    "center": "Center",
    "free": "Free (drag)",
}
ORB_SIZE_CHOICES = (
    ("small", "Small 96px"),
    (0.05, "5%"),
    (0.08, "8%"),
    (0.12, "12%"),
    (0.16, "16%"),
    (0.24, "24%"),
    (0.32, "32%"),
)
ORB_SIZE_LABELS = {key: label for key, label in ORB_SIZE_CHOICES}
DEFAULT_ORB_SETTINGS = {
    "accent": "ultron",
    "mode": "neural",
    "demo": False,
    "position": "top-right",
    "size": "small",
}
# Demo tour: same order and timing as the shared orb's DEMO_TOUR.
DEMO_TOUR = (
    ("idle", 2.6),
    ("starting", 1.6),
    ("hearing", 2.6),
    ("thinking", 2.4),
    ("speaking", 3.0),
    ("follow", 2.4),
    ("paused", 1.8),
    ("error", 2.0),
)
_DEMO_S = sum(duration for _state, duration in DEMO_TOUR)


def normalize_orb_settings(raw) -> dict:
    """Return a complete orb look with valid values (shared with the web orb)."""
    data = raw if isinstance(raw, dict) else {}
    accent = str(data.get("accent") or "ultron")
    if accent not in ACCENTS and accent != "power":
        accent = "ultron"
    mode = str(data.get("mode") or "neural")
    if mode not in ORB_MODES:
        mode = "neural"
    position = str(data.get("position") or "top-right")
    if position not in ORB_POSITIONS:
        position = "top-right"
    size = data.get("size", "small")
    if size != "small":
        try:
            size = round(min(0.32, max(0.05, float(size))), 3)
        except (TypeError, ValueError):
            size = "small"
    return {
        "accent": accent,
        "mode": mode,
        "demo": bool(data.get("demo")),
        "position": position,
        "size": size,
    }


def size_label(size) -> str:
    if size == "small":
        return ORB_SIZE_LABELS["small"]
    if size in ORB_SIZE_LABELS:
        return ORB_SIZE_LABELS[size]
    return f"{round(float(size) * 100)}%"


def size_value(label: str):
    for value, name in ORB_SIZE_CHOICES:
        if name == label:
            return value
    return "small"


def orb_pixel_size(size, screen_w: float, screen_h: float, scale: float = 1.0) -> int:
    """Pixel size of the orb: 'small' = 96 px, a number = share of the shorter edge."""
    if size == "small":
        return max(1, round(96 * scale))
    try:
        fraction = float(size)
    except (TypeError, ValueError):
        fraction = 0.0
    if fraction <= 0:
        return max(1, round(96 * scale))
    return max(24, round(min(screen_w, screen_h) * fraction))


def orb_position(
    preset: str,
    screen_w: float,
    screen_h: float,
    orb_size: float,
    margin: float = 24.0,
    bottom_margin: float = 90.0,
) -> tuple[int, int]:
    """Top-left (x, y) for a preset position; 'free' stays where it was dragged."""
    if preset == "top-left":
        return round(margin), round(margin)
    if preset == "bottom-right":
        return round(screen_w - orb_size - margin), round(
            screen_h - orb_size - bottom_margin
        )
    if preset == "bottom-left":
        return round(margin), round(screen_h - orb_size - bottom_margin)
    if preset == "center":
        return round((screen_w - orb_size) / 2), round((screen_h - orb_size) / 2)
    return round(screen_w - orb_size - margin), round(margin)


def demo_state(t: float) -> str:
    """State shown by the demo tour at time t (seconds)."""
    local = ((t % _DEMO_S) + _DEMO_S) % _DEMO_S
    for state, duration in DEMO_TOUR:
        if local < duration:
            return state
        local -= duration
    return DEMO_TOUR[-1][0]


def _mix(a, b, t: float) -> tuple[int, int, int]:
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def accent_palette(rgb) -> dict[str, tuple[int, int, int]]:
    """Per-state colours for one accent, tuned like the power-mode palettes."""
    base = tuple(int(v) for v in rgb)
    return {
        "idle": base,
        "follow": _mix(base, (255, 255, 255), 0.14),
        "hearing": _mix(base, (255, 255, 255), 0.20),
        "thinking": _mix(base, (255, 245, 210), 0.20),
        "speaking": _mix(base, (255, 255, 255), 0.06),
        "paused": (110, 110, 110),
        "error": (180, 0, 200),
        "starting": (110, 110, 110),
    }


def orb_accent_rgb(
    accent, white: bool = False, mode: str = "performance"
) -> tuple[int, int, int]:
    """Shared accent colour for the orb and its hover highlights."""
    if isinstance(accent, dict):
        accent = accent.get("accent")
    if white:
        return (231, 236, 243)
    if accent in ACCENTS:
        return ACCENTS[accent][1]
    return {
        "performance": (255, 42, 31),
        "balanced": (47, 155, 255),
        "saver": (61, 255, 168),
    }.get(str(mode), (255, 42, 31))


def colors_for_mode(
    mode: str, white: bool = False, accent: str = "power"
) -> dict[str, tuple[int, int, int]]:
    if white:
        return WHITE_COLORS
    if accent in ACCENTS:
        return accent_palette(ACCENTS[accent][1])
    return POWER_COLORS.get(str(mode), POWER_COLORS["balanced"])


def orb_scene_key(mode: str, white: bool, accent: str, orb_mode: str, size: int) -> str:
    """Cache key for the frames of one orb look."""
    color_key = "white" if white else (accent if accent in ACCENTS else str(mode))
    return f"{color_key}:{orb_mode}:{size}"


def music_glow_energy(phase: float) -> float:
    """Music pulse in roughly 0..0.73: a beat plus a slow energy swell."""
    import math

    beat = math.pow(0.5 + 0.5 * math.sin(phase * 2 * math.pi * 1.9), 2)
    energy = 0.55 * beat + 0.18 * math.sin(phase * 2 * math.pi * 0.95 + 0.6)
    return max(0.0, energy)


def glow_overlay(rgb, size: int = 96, levels: int = 6):
    """Accent glow discs drawn over the orb while music plays.

    One disc for each glow strength, from faint to bright, so the widget can
    pulse the glow like the macOS orb.
    """
    import numpy as np
    from PIL import Image

    big = size * 2
    yy, xx = np.mgrid[0:big, 0:big].astype(np.float32)
    nx = (xx - (big - 1) / 2) / (big / 2)
    ny = (yy - (big - 1) / 2) / (big / 2)
    r = np.sqrt(nx * nx + ny * ny)
    falloff = np.clip(1.0 - r / 0.98, 0.0, 1.0) ** 1.6
    col = np.array(rgb, np.float32)
    frames = []
    for i in range(max(1, levels)):
        strength = (i + 1) / max(1, levels)
        arr = np.empty((big, big, 4), np.uint8)
        arr[..., :3] = col.astype(np.uint8)
        arr[..., 3] = (falloff * (0.06 + 0.55 * strength) * 255).astype(np.uint8)
        frames.append(Image.fromarray(arr, "RGBA").resize((size, size), Image.LANCZOS))
    return frames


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


_CLASSIC_MESH = None


def _classic_mesh_data():
    global _CLASSIC_MESH
    if _CLASSIC_MESH is not None:
        return _CLASSIC_MESH
    import numpy as np

    shell, inner, links = 120, 40, 2
    n = shell + inner
    rs = np.random.RandomState(7)
    pts = np.zeros((n, 3), np.float32)
    golden = np.pi * (3 - np.sqrt(5))
    for i in range(shell):
        y = 1 - (i / (shell - 1)) * 2
        ring = np.sqrt(max(0.0, 1 - y * y))
        r = 0.74 + rs.rand() * 0.28
        pts[i] = (np.cos(golden * i) * ring * r, y * r, np.sin(golden * i) * ring * r)
    for i in range(inner):
        u = rs.rand() * 2 - 1
        a = rs.rand() * 2 * np.pi
        ring = np.sqrt(1 - u * u)
        r = 0.12 + (rs.rand() ** 0.7) * 0.55
        pts[shell + i] = (np.cos(a) * ring * r, u * r, np.sin(a) * ring * r)
    diff = pts[:, None, :] - pts[None, :, :]
    d2 = np.sum(diff * diff, axis=2)
    np.fill_diagonal(d2, 1e9)
    edges = set()
    for i in range(n):
        count = links if i < shell else links + 1
        for j in np.argsort(d2[i])[:count]:
            a, b = (i, int(j)) if i < int(j) else (int(j), i)
            if a != b:
                edges.add((a, b))
    _CLASSIC_MESH = (pts, np.array(sorted(edges), np.uint16))
    return _CLASSIC_MESH


def classic_frames(rgb, size: int = 96, n: int = 36, active: bool = False):
    """Classic orb: a glowing synapse web on a 3D sphere, like the web
    classic orb. Pre-rendered as a seamless loop.
    """
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    pts, edges = _classic_mesh_data()
    col = tuple(int(v) for v in rgb)
    big = size * 3
    c = big / 2
    R = big * 0.33
    frames = []
    turns = 2 if active else 1
    for i in range(n):
        th = 2 * np.pi * i / n * turns
        p = pts.copy()
        wave = 1 + 0.10 * np.sin(p[:, 1] * 5.0 + th * 2) * np.cos(
            p[:, 0] * 4.0 - th
        )
        if active:
            wave = wave + 0.06 * np.sin(6 * th + p[:, 2] * 4.0)
        p = p * wave[:, None]
        cy, sy = np.cos(th), np.sin(th)
        x1 = p[:, 0] * cy + p[:, 2] * sy
        z1 = -p[:, 0] * sy + p[:, 2] * cy
        y1 = p[:, 1]
        ax = 0.38
        cx, sx = np.cos(ax), np.sin(ax)
        y2 = y1 * cx - z1 * sx
        z2 = y1 * sx + z1 * cx
        f = 3.2
        persp = f / (f - z2)
        px = c + x1 * R * persp
        py = c + y2 * R * persp
        depth = np.clip((z2 + 1.0) / 2.0, 0, 1)

        img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        halo = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        r0 = R * 1.20
        ImageDraw.Draw(halo).ellipse(
            (c - r0, c - r0, c + r0, c + r0), fill=col + (46,)
        )
        img = Image.alpha_composite(
            img, halo.filter(ImageFilter.GaussianBlur(big * 0.16))
        )
        d = ImageDraw.Draw(img)
        glow = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        dg = ImageDraw.Draw(glow)
        width = max(1, round(big * 0.006))
        for a, b in edges:
            za = float(depth[a]) + float(depth[b])
            alpha = int(22 + 120 * min(1.0, za * 0.55))
            line = [(float(px[a]), float(py[a])), (float(px[b]), float(py[b]))]
            d.line(line, fill=col + (alpha,), width=width)
            dg.line(line, fill=col + (alpha,), width=max(1, width * 2))
        img = Image.alpha_composite(
            img, glow.filter(ImageFilter.GaussianBlur(big * 0.018))
        )
        dots = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        dd = ImageDraw.Draw(dots)
        nr = max(1.0, big * 0.010)
        for idx in range(len(px)):
            a = int(90 + 140 * depth[idx])
            rr = nr * (0.7 + 0.8 * depth[idx])
            dd.ellipse(
                (px[idx] - rr, py[idx] - rr, px[idx] + rr, py[idx] + rr),
                fill=col + (a,),
            )
        img = Image.alpha_composite(img, dots)
        core = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        cr = R * (0.30 + 0.05 * np.sin(2 * th) + (0.06 if active else 0))
        ImageDraw.Draw(core).ellipse(
            (c - cr, c - cr, c + cr, c + cr),
            fill=(255, 255, 255, 120 if active else 80),
        )
        img = Image.alpha_composite(
            img, core.filter(ImageFilter.GaussianBlur(big * 0.06))
        )
        frames.append(img.resize((size, size), Image.LANCZOS))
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
