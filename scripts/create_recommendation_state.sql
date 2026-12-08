CREATE TABLE IF NOT EXISTS public.recommendation_state (
    id integer PRIMARY KEY CHECK (id = 1),
    active_path text NOT NULL,
    previous_path text
);

ALTER TABLE public.recommendation_state ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE ON public.recommendation_state TO service_role;

INSERT INTO storage.buckets (id, name, public)
VALUES ('recommendation-snapshots', 'recommendation-snapshots', false)
ON CONFLICT (id) DO NOTHING;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM storage.buckets
        WHERE id = 'recommendation-snapshots' AND public = true
    ) THEN
        RAISE EXCEPTION 'Existing recommendation-snapshots bucket is public';
    END IF;
END $$;
