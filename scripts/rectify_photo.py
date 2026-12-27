"""Apply vertical keystone / perspective rectification to upward-angled climbing wall photos.

Usage:
    python3 scripts/rectify_photo.py --input wall.jpg --output wall_rectified.jpg --keystone 0.17 --crop-top 0.14
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageOps


def _solve_8x8(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Solve an 8x8 linear system via Gaussian elimination with partial pivoting (pure Python)."""
    n = 8
    a = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(a[r][col]))
        a[col], a[piv] = a[piv], a[col]
        denom = a[col][col]
        if abs(denom) < 1e-12:
            raise ValueError("Singular perspective transform matrix")
        for j in range(col, n + 1):
            a[col][j] /= denom
        for r in range(n):
            if r == col:
                continue
            factor = a[r][col]
            for j in range(col, n + 1):
                a[r][j] -= factor * a[col][j]
    return [a[i][n] for i in range(n)]


def perspective_coeffs(
    src_quad: list[tuple[float, float]],
    dst_quad: list[tuple[float, float]],
) -> tuple[float, ...]:
    """Compute Pillow Transform.PERSPECTIVE coefficients mapping dst -> src."""
    matrix: list[list[float]] = []
    rhs: list[float] = []
    for (sx, sy), (dx, dy) in zip(src_quad, dst_quad):
        matrix.append([dx, dy, 1.0, 0.0, 0.0, 0.0, -sx * dx, -sx * dy])
        rhs.append(sx)
        matrix.append([0.0, 0.0, 0.0, dx, dy, 1.0, -sy * dx, -sy * dy])
        rhs.append(sy)
    return tuple(_solve_8x8(matrix, rhs))


def rectify_keystone(
    in_path: Path,
    out_path: Path,
    keystone: float = 0.17,
    crop_top: float = 0.14,
    crop_bottom: float = 0.0,
) -> tuple[int, int]:
    """Expand top edge horizontally to correct upward-looking camera convergence."""
    with Image.open(in_path) as raw:
        im = ImageOps.exif_transpose(raw).convert("RGB")
        w, h = im.size
        inset = w * keystone
        src_quad = [
            (inset, 0.0),          # top-left
            (w - inset, 0.0),      # top-right
            (float(w), float(h)),  # bottom-right
            (0.0, float(h)),       # bottom-left
        ]
        dst_quad = [
            (0.0, 0.0),
            (float(w), 0.0),
            (float(w), float(h)),
            (0.0, float(h)),
        ]
        coeffs = perspective_coeffs(src_quad, dst_quad)
        rectified = im.transform((w, h), Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BICUBIC)

        y0 = int(round(h * crop_top))
        y1 = int(round(h * (1.0 - crop_bottom)))
        if y1 > y0:
            rectified = rectified.crop((0, y0, w, y1))

        out_path.parent.mkdir(parents=True, exist_ok=True)
        rectified.save(out_path, format="JPEG", quality=92, optimize=True)
        return rectified.size


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--keystone", type=float, default=0.17, help="Top horizontal inset fraction (default 0.17).")
    parser.add_argument("--crop-top", type=float, default=0.14, help="Fraction to trim from top (default 0.14).")
    parser.add_argument("--crop-bottom", type=float, default=0.0, help="Fraction to trim from bottom.")
    args = parser.parse_args()
    size = rectify_keystone(args.input, args.output, args.keystone, args.crop_top, args.crop_bottom)
    print(f"Rectified {args.input.name} -> {args.output} ({size[0]}x{size[1]})")


if __name__ == "__main__":
    main()
