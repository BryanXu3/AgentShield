-- Owned by the issuing service. Installed independently in the two disposable databases.
CREATE TABLE posting.permit (
    job_id integer PRIMARY KEY,
    task_id integer NOT NULL,
    actor_id integer NOT NULL,
    project_id integer NOT NULL,
    grant_id text NOT NULL UNIQUE,
    version bigint NOT NULL CHECK (version > 0),
    active boolean NOT NULL,
    actor text NOT NULL,
    agent text NOT NULL,
    tenant text NOT NULL,
    session_id text NOT NULL,
    project text NOT NULL,
    task text NOT NULL,
    recipient text NOT NULL,
    purpose text NOT NULL
);

CREATE FUNCTION posting.advance() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' OR
       (NEW.job_id, NEW.task_id, NEW.actor_id, NEW.project_id, NEW.grant_id)
       IS DISTINCT FROM
       (OLD.job_id, OLD.task_id, OLD.actor_id, OLD.project_id, OLD.grant_id) THEN
        RAISE EXCEPTION 'Preserve the posting registration';
    END IF;
    NEW.version := OLD.version + 1;
    RETURN NEW;
END;
$$;
CREATE TRIGGER advance_version BEFORE UPDATE OR DELETE ON posting.permit
FOR EACH ROW EXECUTE FUNCTION posting.advance();

-- The publisher can acquire a row lock without UPDATE privileges on the permit.
CREATE FUNCTION posting.hold(integer) RETURNS SETOF posting.permit
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, posting, pg_temp AS $$
    SELECT * FROM posting.permit WHERE job_id=$1 FOR UPDATE;
$$;
REVOKE ALL ON FUNCTION posting.hold(integer) FROM PUBLIC;
GRANT USAGE ON SCHEMA posting TO board_writer;
GRANT SELECT ON posting.permit TO board_writer;
GRANT EXECUTE ON FUNCTION posting.hold(integer) TO board_writer;
