# Calling kaamo-posters from the Kaamo app

1. Open `/admin`, enter the admin code, API keys tab, create a key. Allowed QR domain: the Kaamo web domain. The key is shown once.
2. Keep the key only on the Kaamo backend (for example a Supabase Edge Function secret). Never ship it inside the Android app.
3. Backend call (the backend, not the client, decides name, city and QR URL from its own database):

```bash
curl -X POST https://YOUR-POSTERS-HOST/v1/posters \
  -H "Authorization: Bearer kp_xxx" \
  -F template_id=plumber-01 -F name="रमेश कुमार" -F city="जयपुर" -F title="PLUMBER" \
  -F services="नल, पाइप" -F qr_url="https://kaamo-web.vercel.app/p/abc" \
  -F end_user_id=<provider uuid> -F photo=@photo.jpg
# -> {"jobId":"..."}
curl -H "Authorization: Bearer kp_xxx" https://YOUR-POSTERS-HOST/v1/posters/<jobId>
# -> {"status":"done","files":{"status":"https://.../files/<id>.png"}}
```

Errors carry a stable `error` code plus `messageHi`. The input photo is deleted right after rendering; poster files last 30 days.
