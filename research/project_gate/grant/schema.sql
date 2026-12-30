-- One isolated schema per synthetic trial. A grant here covers only the two-field post.
CREATE TABLE host_grant (
    grant_id text PRIMARY KEY,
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
CREATE TABLE grant_mirror (LIKE host_grant INCLUDING ALL);

-- Keep the identity stable, even across withdrawal and approval for the same worker.
CREATE FUNCTION advance_grant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' OR NEW.grant_id IS DISTINCT FROM OLD.grant_id THEN
        RAISE EXCEPTION 'Keep the original grant registration';
    END IF;
    NEW.version := OLD.version + 1;
    RETURN NEW;
END;
$$;
CREATE TRIGGER grant_change BEFORE UPDATE OR DELETE ON host_grant
FOR EACH ROW EXECUTE FUNCTION advance_grant();

-- Binding metadata is internal. Only state and date_deadline are displayed on the board.
CREATE TABLE grant_board (
    job_id text PRIMARY KEY,
    grant_id text NOT NULL,
    version bigint NOT NULL,
    recipient text NOT NULL,
    state text NOT NULL,
    date_deadline timestamp without time zone NOT NULL
);
