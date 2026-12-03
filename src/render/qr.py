"""Scannable ISO/IEC 18004 QR Code generator (uses qrcode if installed, else pure Python)."""

from __future__ import annotations

from typing import List, Tuple

from PIL import Image, ImageDraw

from src.render.palette import hex_to_rgb

# --- Pure-Python ISO/IEC 18004 Byte-Mode QR Encoder (EC Level M, Versions 1..6) ---
# Used automatically if the optional `qrcode` package is not installed.

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree: int) -> List[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, factor)
        poly = nxt
    return poly


def _rs_encode(data: List[int], ec_len: int) -> List[int]:
    gen = _rs_gen_poly(ec_len)
    buf = data + [0] * ec_len
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


# Version specs for EC Level M: (version, total_data_codewords, num_blocks, ec_per_block, align_positions)
_VERSION_SPECS_M = [
    (1, 16, 1, 10, []),
    (2, 28, 1, 16, [6, 18]),
    (3, 44, 1, 26, [6, 22]),
    (4, 64, 2, 18, [6, 26]),
    (5, 86, 2, 24, [6, 30]),
    (6, 108, 4, 16, [6, 34]),
]

# Precomputed 15-bit format strings for EC level M (bits 00) and mask 0..7 (with BCH + XOR 0x5412)
_FORMAT_INFO_M = [
    0x5412,
    0x5125,
    0x5E7C,
    0x5B4B,
    0x45F9,
    0x40CE,
    0x4F97,
    0x4AA0,
]


def _encode_qr_matrix(url: str) -> List[List[bool]]:
    payload = url.encode("utf-8")
    spec = None
    for s in _VERSION_SPECS_M:
        # 4 bits mode + 8 bits length + 8*len(payload) + 4 bits terminator <= data_cw * 8
        if len(payload) + 2 <= s[1]:
            spec = s
            break
    if spec is None:
        raise ValueError("QR URL too long for versions 1..6")

    ver, data_cw, num_blocks, ec_per_block, align_pos = spec
    size = ver * 4 + 17

    # 1. Build data bit stream (Byte mode = 0100)
    bits: List[int] = [0, 1, 0, 0]
    for shift in range(7, -1, -1):
        bits.append((len(payload) >> shift) & 1)
    for b in payload:
        for shift in range(7, -1, -1):
            bits.append((b >> shift) & 1)
    # Terminator (up to 4 zeros)
    max_bits = data_cw * 8
    bits.extend([0] * min(4, max_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    codewords = [
        int("".join(str(b) for b in bits[i : i + 8]), 2) for i in range(0, len(bits), 8)
    ]
    pad_bytes = [0xEC, 0x11]
    p_idx = 0
    while len(codewords) < data_cw:
        codewords.append(pad_bytes[p_idx % 2])
        p_idx += 1

    # 2. Split into RS blocks & interleave
    blk_len = data_cw // num_blocks
    data_blocks = [codewords[i * blk_len : (i + 1) * blk_len] for i in range(num_blocks)]
    ec_blocks = [_rs_encode(b, ec_per_block) for b in data_blocks]

    final_cw: List[int] = []
    for i in range(blk_len):
        for b in data_blocks:
            final_cw.append(b[i])
    for i in range(ec_per_block):
        for eb in ec_blocks:
            final_cw.append(eb[i])

    final_bits: List[int] = []
    for cw in final_cw:
        for shift in range(7, -1, -1):
            final_bits.append((cw >> shift) & 1)

    # 3. Initialize module grid & function pattern reservation
    grid: List[List[int]] = [[0] * size for _ in range(size)]
    is_func: List[List[bool]] = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            is_func[r][c] = True

    def _draw_finder(tr: int, tc: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = tr + dr, tc + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    val = 1 if (in_outer and (on_border or in_center)) else 0
                    _set_func(r, c, val)

    _draw_finder(0, 0)
    _draw_finder(0, size - 7)
    _draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        _set_func(6, i, 1 if i % 2 == 0 else 0)
        _set_func(i, 6, 1 if i % 2 == 0 else 0)

    # Alignment patterns
    for ar in align_pos:
        for ac in align_pos:
            if is_func[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (max(abs(dr), abs(dc)) in (0, 2)) else 0
                    _set_func(ar + dr, ac + dc, val)

    # Dark module & reserve format info areas
    _set_func(size - 8, 8, 1)
    for i in range(9):
        if not is_func[8][i]:
            _set_func(8, i, 0)
        if not is_func[i][8]:
            _set_func(i, 8, 0)
    for i in range(8):
        _set_func(8, size - 1 - i, 0)
        _set_func(size - 1 - i, 8, 0)

    # 4. Place data bits (2-column zigzag)
    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[row][c]:
                    grid[row][c] = final_bits[bit_idx] if bit_idx < len(final_bits) else 0
                    bit_idx += 1
        upward = not upward
        col -= 2

    # 5. Apply Mask 0 ((r + c) % 2 == 0) and write format info
    mask_id = 0
    for r in range(size):
        for c in range(size):
            if not is_func[r][c] and (r + c) % 2 == 0:
                grid[r][c] ^= 1

    fmt = _FORMAT_INFO_M[mask_id]
    # Format bits around top-left finder
    for i in range(6):
        grid[8][i] = (fmt >> (14 - i)) & 1
    grid[8][7] = (fmt >> 8) & 1
    grid[8][8] = (fmt >> 7) & 1
    grid[7][8] = (fmt >> 6) & 1
    for i in range(6):
        grid[5 - i][8] = (fmt >> (5 - i)) & 1
    # Format bits around bottom-left and top-right finders
    for i in range(7):
        grid[size - 1 - i][8] = (fmt >> (14 - i)) & 1
    for i in range(8):
        grid[8][size - 8 + i] = (fmt >> (7 - i)) & 1

    return [[bool(cell) for cell in row] for row in grid]


def render_qr(url: str, size: int, fg_hex: str, bg_hex: str) -> Image.Image:
    """Render a crisp, scannable QR code with rounded container and quiet zone."""
    fg = hex_to_rgb(fg_hex)
    bg = hex_to_rgb(bg_hex)

    try:
        import qrcode  # type: ignore

        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=2,
        )
        qr.add_data(url)
        qr.make(fit=True)
        matrix = qr.get_matrix()
    except ImportError:
        raw = _encode_qr_matrix(url)
        border = 2
        n = len(raw)
        matrix = (
            [[False] * (n + border * 2) for _ in range(border)]
            + [[False] * border + row + [False] * border for row in raw]
            + [[False] * (n + border * 2) for _ in range(border)]
        )

    modules = len(matrix)
    # Render integer-scaled modules first so edges stay razor-sharp
    scale = max(2, size // modules)
    qr_px = modules * scale
    qr_img = Image.new("RGB", (qr_px, qr_px), bg)
    draw = ImageDraw.Draw(qr_img)
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                x0, y0 = c * scale, r * scale
                draw.rectangle([x0, y0, x0 + scale - 1, y0 + scale - 1], fill=fg)

    # Center inside exact target square with bg padding
    canvas = Image.new("RGBA", (size, size), bg + (255,))
    if qr_px > size:
        qr_img = qr_img.resize((size, size), Image.Resampling.NEAREST)
        canvas.paste(qr_img.convert("RGBA"), (0, 0))
    else:
        ox = (size - qr_px) // 2
        oy = (size - qr_px) // 2
        canvas.paste(qr_img.convert("RGBA"), (ox, oy))
    return canvas
