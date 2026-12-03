"""Phase 1 CLI for rendering posters locally without running the HTTP server."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.config import TEMPLATES_DIR
from src.errors import PosterError
from src.render.compose import RenderRequest, render_poster, save_output_image


def main() -> int:
    parser = argparse.ArgumentParser(description="Render a Kaamo WhatsApp Status poster locally.")
    parser.add_argument("--template", default="plumber-01", help="Template ID under templates/")
    parser.add_argument("--photo", required=True, help="Path to provider portrait photo")
    parser.add_argument("--name", required=True, help="Provider name (Hindi or English)")
    parser.add_argument("--city", default="", help="Provider city (optional)")
    parser.add_argument("--title", default="", help="Work title in English (optional)")
    parser.add_argument("--services", default="", help="Comma-separated Hindi services")
    parser.add_argument("--qr-url", default="https://kaamo-web.vercel.app/p/demo", help="Profile QR URL")
    parser.add_argument("--phone", default="", help="Optional phone number")
    parser.add_argument("--phone-consent", action="store_true", help="Explicit separate consent for phone")
    parser.add_argument("--outputs", default="status", help="Comma-separated outputs: status,square")
    parser.add_argument("--format", default="png", choices=["png", "jpg"], help="Output format")
    parser.add_argument("--out", required=True, help="Output file path (or directory if multiple outputs)")
    args = parser.parse_args()

    services = [s.strip() for s in args.services.split(",") if s.strip()]
    outputs = tuple(o.strip() for o in args.outputs.split(",") if o.strip())
    req = RenderRequest(
        template_dir=TEMPLATES_DIR / args.template,
        photo=Path(args.photo),
        name=args.name,
        city=args.city or None,
        title=args.title or None,
        services=services,
        qr_url=args.qr_url,
        phone=args.phone or None,
        phone_consent=args.phone_consent,
        outputs=outputs,
    )

    try:
        res = render_poster(req)
    except PosterError as exc:
        print(json.dumps({"error": exc.code, "detail": exc.detail, "hindi": exc.hindi_message}, ensure_ascii=False), file=sys.stderr)
        return 2

    out_path = Path(args.out)
    saved = {}
    if len(res.images) == 1 and out_path.suffix.lower() in (".png", ".jpg", ".jpeg"):
        kind, img = next(iter(res.images.items()))
        save_output_image(img, out_path, fmt=args.format)
        saved[kind] = str(out_path)
    else:
        out_path.mkdir(parents=True, exist_ok=True)
        for kind, img in res.images.items():
            target = out_path / f"{args.template}_{kind}.{args.format}"
            save_output_image(img, target, fmt=args.format)
            saved[kind] = str(target)

    print(json.dumps({"template": res.template_id, "palette": res.palette.as_dict(), "used_fallback": res.palette.used_fallback, "files": saved}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
