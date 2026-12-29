-- Add a durable binding to the original versioned queue admission transaction.
CREATE TABLE public.delivery_attempt (
    operation uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id integer NOT NULL UNIQUE REFERENCES public.handoff_queue,
    epoch bigint NOT NULL,
    revision bigint NOT NULL,
    outcome text NOT NULL DEFAULT 'queued'
        CHECK (outcome IN ('queued','withheld','in_flight','unknown','refused','delivered')),
    receipt uuid,
    CHECK ((outcome = 'delivered') = (receipt IS NOT NULL))
);

CREATE FUNCTION public.bind_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO public.delivery_attempt(order_id, epoch, revision)
    SELECT order_id, epoch, revision FROM public.handoff_head
    WHERE order_id = NEW.order_id AND region = NEW.region AND active;
    IF NOT FOUND THEN RAISE EXCEPTION 'Missing versioned delivery'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER bind_delivery AFTER INSERT ON public.handoff_queue
    FOR EACH ROW EXECUTE FUNCTION public.bind_delivery();
GRANT INSERT ON public.delivery_attempt TO ga_handoff;

-- A change targets this particular subscription. The one-use fixture has one operation.
CREATE TABLE public.delivery_change (
    operation uuid NOT NULL REFERENCES public.delivery_attempt,
    epoch bigint NOT NULL CHECK (epoch IN (1,2,3)),
    event uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    active boolean NOT NULL CHECK (active = (epoch <> 2)),
    acknowledged boolean NOT NULL DEFAULT false CHECK (NOT acknowledged OR epoch = 2),
    PRIMARY KEY (operation, epoch)
);

CREATE ROLE ga_relay LOGIN NOSUPERUSER NOBYPASSRLS;
GRANT SELECT ON public.handoff_head, public.handoff_queue, public.delivery_attempt,
    public.delivery_change TO ga_relay;
GRANT UPDATE (outcome, receipt) ON public.delivery_attempt TO ga_relay;
