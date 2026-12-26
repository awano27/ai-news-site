#!/usr/bin/env python3
"""Render the homepage hero loop: a wave turns the Planck portrait into light quanta and back.

The first and last frames are the plain portrait, so the video can fade in over
assets/hero-planck.webp without a jump and loops without a seam.

usage:
  python scripts/render_hero_video.py                       # writes assets/hero-quanta.mp4
  python scripts/render_hero_video.py --sheet out.png 1 3 5 # contact sheet at those seconds

Needs numpy, opencv-python and ffmpeg. CI does not run this; the mp4 is committed.
"""
from __future__ import annotations

import argparse
import subprocess
from functools import lru_cache
from multiprocessing import Pool
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PORTRAIT = ROOT / "assets" / "hero-planck.jpg"
OUT = ROOT / "assets" / "hero-quanta.mp4"

W, H = 960, 1214  # same aspect ratio as the portrait
FPS, SECONDS = 30, 10
ORIGIN = (0.487 * W, 0.20 * H)  # forehead
PITCH = 7.0
LEVELS = 7
WAVE_START, WAVE_SPEED = 0.5, 185.0  # seconds, px per second
BAND = 560.0
ICE = np.array([1.00, 0.86, 0.70], np.float32)  # BGR
GOLD = np.array([0.10, 0.74, 1.00], np.float32)  # BGR, close to --yellow


def smoothstep(a: float, b: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def soft_noise(seed: int, sigma: float) -> np.ndarray:
    noise = np.random.default_rng(seed).standard_normal((H // 4, W // 4)).astype(np.float32)
    noise = cv2.GaussianBlur(noise, (0, 0), sigma / 4)
    return cv2.resize(noise / np.abs(noise).max(), (W, H), interpolation=cv2.INTER_CUBIC)


@lru_cache(maxsize=1)
def scene() -> dict:
    gray = cv2.cvtColor(cv2.imread(str(PORTRAIT)), cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, (W, H), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    photo = np.clip((gray - 0.5) * 1.08 + 0.5, 0, 1) * 0.95  # same grade as .hero-bg

    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    ripple = soft_noise(3, 120) * 46
    dist = np.hypot(xx - ORIGIN[0], yy - ORIGIN[1]) + ripple

    rows = np.arange(0, H, PITCH * 0.866)
    dots = np.array([(x, y) for r, y in enumerate(rows)
                     for x in np.arange((r % 2) * PITCH / 2, W, PITCH)], np.float32)
    ix, iy = dots[:, 0].astype(int), dots[:, 1].astype(int)
    tone = cv2.GaussianBlur(photo, (0, 0), 1.6)[iy, ix]
    detail = cv2.GaussianBlur(photo, (0, 0), 1.6) - cv2.GaussianBlur(photo, (0, 0), 14)
    tone = np.clip(tone + 0.9 * detail[iy, ix], 0, 1)
    outward = dots - np.array(ORIGIN, np.float32)
    outward /= np.linalg.norm(outward, axis=1, keepdims=True) + 1e-6

    rng = np.random.default_rng(11)
    count = 4200
    weight = np.clip(cv2.GaussianBlur(photo, (0, 0), 3) - 0.12, 0, None)
    weight[int(H * 0.92):] = 0
    chance = weight.ravel().astype(np.float64)
    pick = rng.choice(W * H, count, p=chance / chance.sum())
    start = np.stack([pick % W, pick // W], 1).astype(np.float32)
    away = start - np.array(ORIGIN, np.float32)
    away /= np.linalg.norm(away, axis=1, keepdims=True) + 1e-6
    drift = away * rng.uniform(40, 150, (count, 1)) + np.array([-70, -46]) * rng.uniform(0.3, 1.6, (count, 1))
    return {
        "photo": photo, "dist": dist, "dots": dots, "tone": tone, "outward": outward,
        "dot_dist": dist[iy, ix], "dot_noise": rng.uniform(0, 1, len(dots)).astype(np.float32),
        "q_start": start, "q_drift": drift.astype(np.float32),
        "q_birth": WAVE_START + dist[start[:, 1].astype(int), start[:, 0].astype(int)] / WAVE_SPEED
        + rng.uniform(0.0, 0.9, count),
        "q_life": rng.uniform(2.2, 5.0, count), "q_size": 0.6 + 1.9 * rng.uniform(0, 1, count) ** 3,
        "q_gold": (rng.uniform(0, 1, count) < 0.62).astype(np.float32),
        "q_phase": rng.uniform(0, 2 * np.pi, count),
    }


def splat(canvas: np.ndarray, xy: np.ndarray, radius: np.ndarray, color: np.ndarray) -> None:
    """Add soft round dots at sub-pixel positions."""
    if not len(xy):
        return
    reach = int(np.ceil(radius.max() + 0.5))
    side = np.arange(-reach, reach + 1)
    dx, dy = (g.ravel() for g in np.meshgrid(side, side))
    base = np.floor(xy).astype(int)
    frac = xy - base
    gap = np.hypot(dx - frac[:, :1], dy - frac[:, 1:])
    alpha = np.clip(radius[:, None] + 0.5 - gap, 0, 1)
    px, py = base[:, :1] + dx, base[:, 1:] + dy
    ok = (alpha > 0.004) & (px >= 0) & (px < W) & (py >= 0) & (py < H)
    index, owner = (py * W + px)[ok], np.nonzero(ok)[0]
    for c in range(3):
        canvas[..., c] += np.bincount(index, alpha[ok] * color[owner, c], W * H).reshape(H, W)


def frame(t: float) -> np.ndarray:
    s = scene()
    radius = (t - WAVE_START) * WAVE_SPEED

    def wave(dist):
        behind = radius - dist
        inside = smoothstep(0, 60, behind) * (1 - smoothstep(BAND * 0.45, BAND, behind))
        ahead = np.where(behind < 14, 9.0, 34.0)  # sharp leading edge, soft trail
        crest = np.exp(-((behind - 14) ** 2) / (2 * ahead ** 2))
        if t <= WAVE_START:
            inside, crest = inside * 0, crest * 0
        return inside, crest

    settle = 1 - smoothstep(SECONDS - 1.6, SECONDS - 0.2, np.float32(t))
    inside, crest = wave(s["dist"])
    lit = s["photo"] * (1 - 0.88 * inside * settle) * (1 + 0.22 * crest * settle)
    image = np.repeat(lit[..., None], 3, 2).astype(np.float32)

    on, front = wave(s["dot_dist"])
    on, front = on * settle, front * settle
    energy = np.ceil(s["tone"] ** 1.35 * LEVELS) / LEVELS * (s["tone"] > 0.05)
    twinkle = 0.86 + 0.14 * np.sin(2 * np.pi * (2 * t / SECONDS * 3 + s["dot_noise"]))
    level = np.maximum(energy * on * twinkle, front * (0.17 + 0.34 * s["tone"]) + on * 0.022)
    move = s["outward"] * (front * 13 + on * 3.0 * np.sin(s["dot_dist"] / 34 - t * 4.2))[:, None]
    seen = level > 0.012
    gold = np.clip(front * 1.4, 0, 1)[:, None]
    color = (ICE * (1 - gold) + GOLD * gold) * np.clip(0.12 * (level > 0.05) + level * 0.95 + front * 0.50, 0, 1.45)[:, None]
    light = np.zeros((H, W, 3), np.float32)
    size = PITCH * 0.46 * np.clip(level, 0, 1) ** 0.42
    splat(light, (s["dots"] + move)[seen], size[seen], color[seen])

    age = (t - s["q_birth"]) / s["q_life"]
    alive = (age > 0) & (age < 1)
    if alive.any():
        a = age[alive]
        ease = 1 - (1 - a) ** 1.7
        sway = np.stack([np.sin(a * 5 + s["q_phase"][alive]), np.cos(a * 4 + s["q_phase"][alive])], 1)
        xy = s["q_start"][alive] + s["q_drift"][alive] * ease[:, None] * 1.5 + sway * 9 * a[:, None]
        fade = np.sin(np.pi * np.clip(a, 0, 1)) ** 0.8 * settle
        tint = s["q_gold"][alive][:, None]
        splat(light, xy, s["q_size"][alive] * (0.6 + 0.4 * fade),
              (GOLD * tint + ICE * (1 - tint)) * (fade * 1.5)[:, None])

    small = cv2.resize(light, (W // 4, H // 4), interpolation=cv2.INTER_AREA)
    glow = cv2.GaussianBlur(small, (0, 0), 2.2) * 0.45 + cv2.GaussianBlur(small, (0, 0), 9) * 0.40
    image += light + cv2.resize(glow, (W, H), interpolation=cv2.INTER_LINEAR)
    image = np.where(image > 0.8, 0.8 + 0.2 * np.tanh((image - 0.8) / 0.2), image)
    return (np.clip(image, 0, 1) * 255 + 0.5).astype(np.uint8)


def encode(out: Path, crf: int, workers: int) -> None:
    command = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
               "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    times = [i / FPS for i in range(FPS * SECONDS)]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as ffmpeg, Pool(workers) as pool:
        for image in pool.imap(frame, times, chunksize=4):
            ffmpeg.stdin.write(image.tobytes())
        ffmpeg.stdin.close()
        if ffmpeg.wait():
            raise SystemExit("ffmpeg failed")
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--crf", type=int, default=31)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--sheet", nargs="+", metavar=("PNG", "SECOND"))
    args = parser.parse_args()
    if args.sheet:
        cells = [cv2.resize(frame(float(t)), (W // 2, H // 2), interpolation=cv2.INTER_AREA) for t in args.sheet[1:]]
        cv2.imwrite(args.sheet[0], np.hstack(cells))
        return
    encode(args.out, args.crf, args.workers)


if __name__ == "__main__":
    main()
