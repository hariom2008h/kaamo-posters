# kaamo-posters

Standalone Python (FastAPI + Pillow/HarfBuzz + OpenCV) microservice that renders WhatsApp Status (`1080x1920`) and square (`1080x1080`) posters for service providers listed on the **Kaamo** local service directory.

## Key Features
- **Zero-code templates**: Templates are strictly JSON + PNG/JPEG (`.svg`, `.html`, `<script>`, unknown fonts, and off-canvas coordinates are rejected).
- **Accurate Hindi + English rendering**: Bundled `Noto Sans Devanagari` + `Inter` fonts shaped via HarfBuzz (`raqm`) with automatic mixed-script baseline alignment and auto-fit truncation.
- **Photo-driven palettes**: Extracts darkened `bg`, high-contrast (`>= 3:1`) `accent`, and off-white `light` from the provider's portrait, falling back to `fixedColors` on low-saturation/white-on-white photos.
- **Photo quality & face checks**: Rejects tiny (`< 600px`), blurry, side-facing, or faceless photos with stable error codes and Hindi messages.
- **DPDP & directory-only compliance**: Enforces mandatory footer (`Kaamo सिर्फ़ एक डायरेक्टरी है।`), prohibited-terms filtering, optional phone number gated by explicit `phoneConsent: true`, privacy-safe logs, SSRF-safe `photoPath` validation, and immediate deletion of input photo copies after rendering.
- **Starter templates included**: `plumber-01`, `jcb-01`, and `borewell-tractor-01`.

## Local Quickstart

```bash
pip install -r requirements.txt

# 1. Run Phase 1 & Phase 2 tests
python3 -m unittest discover -s tests -v

# 2. Render a poster via CLI
python3 -m src.cli \
  --template plumber-01 \
  --photo tests/fixtures/photo_01_light_navy.jpg \
  --name "श्री लक्ष्मण सिंह राठौड़" \
  --city "चित्तौड़गढ़, राजस्थान" \
  --services "नल व पाइप फिटिंग,पानी की टंकी सफ़ाई,मोटर रिपेयर" \
  --qr-url "https://kaamo-web.vercel.app/p/plumber-laxman" \
  --out ./out_poster.png

# 3. Run the HTTP API locally
export POSTER_API_SECRET="dev-secret-change-me"
uvicorn src.server:app --host 0.0.0.0 --port 8000
```

## Deploy to Render
1. Push this directory as its own repository (`kaamo-posters`).
2. Create a new Render Web Service from `render.yaml` / `Dockerfile`.
3. Set secrets in Render: `POSTER_API_SECRET`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`.
4. Apply `supabase/migrations/001_poster_tables.sql` and deploy `supabase/functions/poster-request/index.ts` in your Kaamo Supabase project.
