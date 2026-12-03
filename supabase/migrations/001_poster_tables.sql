-- Kaamo Poster Service tables & RLS policies (Supabase PostgreSQL)

CREATE TABLE IF NOT EXISTS public.poster_templates (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  categories TEXT[] NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  enabled BOOLEAN NOT NULL DEFAULT FALSE,
  preview_path TEXT NOT NULL,
  files_path TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.poster_consents (
  provider_id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  consented_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  notice_version TEXT NOT NULL,
  phone_consent BOOLEAN NOT NULL DEFAULT FALSE,
  phone_consented_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS public.poster_jobs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  external_job_id TEXT,
  provider_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  template_id TEXT NOT NULL REFERENCES public.poster_templates(id),
  status TEXT NOT NULL CHECK (status IN ('queued', 'rendering', 'done', 'failed')),
  error TEXT,
  output_path TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_poster_jobs_provider_created
  ON public.poster_jobs (provider_id, created_at DESC);

ALTER TABLE public.poster_templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.poster_consents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.poster_jobs ENABLE ROW LEVEL SECURITY;

-- Providers can view enabled templates and only their own jobs/consents
CREATE POLICY "Read enabled templates"
  ON public.poster_templates FOR SELECT
  USING (enabled = TRUE);

CREATE POLICY "Providers read own consents"
  ON public.poster_consents FOR SELECT
  USING (auth.uid() = provider_id);

CREATE POLICY "Providers insert/update own consents"
  ON public.poster_consents FOR ALL
  USING (auth.uid() = provider_id)
  WITH CHECK (auth.uid() = provider_id);

CREATE POLICY "Providers read own poster jobs"
  ON public.poster_jobs FOR SELECT
  USING (auth.uid() = provider_id);
