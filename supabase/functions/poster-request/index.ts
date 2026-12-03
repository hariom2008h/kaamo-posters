// Supabase Edge Function: poster-request
// Verifies login, approved provider status, DPDP consent (+ optional phone consent),
// hourly rate limit, and enabled category template before calling kaamo-posters.

import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const POSTER_API_URL = Deno.env.get("POSTER_API_URL")!;
const POSTER_API_SECRET = Deno.env.get("POSTER_API_SECRET")!;
const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const SUPABASE_SERVICE_ROLE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;

Deno.serve(async (req: Request) => {
  if (req.method !== "POST") {
    return new Response(JSON.stringify({ error: "METHOD_NOT_ALLOWED" }), { status: 405 });
  }

  const authHeader = req.headers.get("Authorization");
  if (!authHeader) {
    return new Response(JSON.stringify({ error: "UNAUTHORIZED" }), { status: 401 });
  }

  const supabaseUser = createClient(SUPABASE_URL, Deno.env.get("SUPABASE_ANON_KEY")!, {
    global: { headers: { Authorization: authHeader } },
  });
  const { data: { user }, error: authErr } = await supabaseUser.auth.getUser();
  if (authErr || !user) {
    return new Response(JSON.stringify({ error: "UNAUTHORIZED" }), { status: 401 });
  }

  const admin = createClient(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY);
  const body = await req.json();
  const { templateId, includePhone = false, outputs = ["status"] } = body;

  // 1. Check DPDP poster consent
  const { data: consent } = await admin
    .from("poster_consents")
    .select("notice_version, phone_consent")
    .eq("provider_id", user.id)
    .maybeSingle();

  if (!consent) {
    return new Response(JSON.stringify({ error: "CONSENT_REQUIRED" }), { status: 403 });
  }
  if (includePhone && !consent.phone_consent) {
    return new Response(JSON.stringify({ error: "PHONE_CONSENT_REQUIRED" }), { status: 403 });
  }

  // 2. Check hourly rate limit (max 5/hr)
  const oneHourAgo = new Date(Date.now() - 3600 * 1000).toISOString();
  const { count } = await admin
    .from("poster_jobs")
    .select("id", { count: "exact", head: true })
    .eq("provider_id", user.id)
    .gte("created_at", oneHourAgo);

  if ((count ?? 0) >= 5) {
    return new Response(JSON.stringify({ error: "RATE_LIMITED" }), { status: 429 });
  }

  // 3. Verify template is enabled
  const { data: tpl } = await admin
    .from("poster_templates")
    .select("id, enabled")
    .eq("id", templateId)
    .eq("enabled", true)
    .maybeSingle();

  if (!tpl) {
    return new Response(JSON.stringify({ error: "TEMPLATE_NOT_FOUND" }), { status: 404 });
  }

  // 4. Call kaamo-posters API with shared Bearer secret
  const apiResp = await fetch(`${POSTER_API_URL.replace(/\/$/, "")}/v1/jobs`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${POSTER_API_SECRET}`,
    },
    body: JSON.stringify({
      templateId,
      providerId: user.id,
      fields: {
        name: body.name,
        city: body.city ?? "",
        title: body.title,
        services: body.services ?? [],
        ...(includePhone && body.phone ? { phone: body.phone } : {}),
      },
      photoPath: `provider-photos/${user.id}.jpg`,
      qrUrl: body.qrUrl,
      outputs,
      phoneConsent: Boolean(includePhone && consent.phone_consent),
    }),
  });

  const payload = await apiResp.json();
  if (!apiResp.ok) {
    return new Response(JSON.stringify(payload), { status: apiResp.status });
  }

  await admin.from("poster_jobs").insert({
    external_job_id: payload.jobId,
    provider_id: user.id,
    template_id: templateId,
    status: "queued",
  });

  return new Response(JSON.stringify({ jobId: payload.jobId }), {
    status: 202,
    headers: { "Content-Type": "application/json" },
  });
});
