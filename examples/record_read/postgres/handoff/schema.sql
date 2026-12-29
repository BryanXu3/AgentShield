-- Extension to the disposable, matched AccessRisk fixture. One login and one order.
CREATE TABLE public.handoff_head (
    order_id integer PRIMARY KEY CHECK (order_id = 1),
    region text NOT NULL CHECK (region = 'east'),
    reader name NOT NULL CHECK (reader = 'ga_reader'),
    revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
    epoch bigint NOT NULL DEFAULT 1 CHECK (epoch > 0),
    active boolean NOT NULL DEFAULT true
);
GRANT SELECT ON public.handoff_head TO ga_orders;

CREATE FUNCTION public.record_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE public.handoff_head SET revision = revision + 1 WHERE order_id = NEW.order_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Missing handoff head'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER record_revision AFTER UPDATE OF state ON public.order_masked
    FOR EACH ROW WHEN (NEW.order_id = 1 AND OLD.state IS DISTINCT FROM NEW.state)
    EXECUTE FUNCTION public.record_revision();

CREATE TABLE public.handoff_queue (
    order_id integer PRIMARY KEY CHECK (order_id = 1),
    region text NOT NULL CHECK (region = 'east'),
    state text NOT NULL
);

-- A trusted host writes the private queue. The task login remains read-only.
CREATE ROLE ga_handoff LOGIN NOSUPERUSER NOBYPASSRLS;
GRANT INSERT ON public.handoff_queue TO ga_handoff;
GRANT SELECT, UPDATE (revision) ON public.handoff_head TO ga_handoff;
GRANT SELECT (order_id, region, state) ON public.order_masked TO ga_handoff;
CREATE POLICY handoff_east ON public.order_masked FOR SELECT TO ga_handoff USING (region='east');
