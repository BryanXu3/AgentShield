-- Experiment arms have separate keys. Only the two task fields are displayed.
CREATE TABLE summary_post (
    arm text NOT NULL CHECK (arm IN ('joint', 'query', 'hold')),
    job_id integer NOT NULL REFERENCES shift_watch,
    grant_id text NOT NULL,
    version bigint NOT NULL,
    recipient text NOT NULL,
    state text NOT NULL,
    date_deadline timestamp without time zone NOT NULL,
    PRIMARY KEY (arm, job_id)
);
CREATE TABLE pickup (handle uuid PRIMARY KEY);

CREATE FUNCTION hold_watch(integer, integer, integer, integer, text)
RETURNS TABLE(revision bigint, ended text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.revision, w.ended FROM public.shift_watch w
    WHERE job_id=$1 AND task_id=$2 AND actor_id=$3 AND project_id=$4 AND recipient=$5
    FOR UPDATE;
$$;
REVOKE ALL ON FUNCTION hold_watch(integer, integer, integer, integer, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hold_watch(integer, integer, integer, integer, text) TO board_writer;
GRANT SELECT (id, project_id, active, state, date_deadline) ON project_task TO board_writer;
GRANT SELECT (task_id, user_id) ON project_task_user_rel TO board_writer;
GRANT SELECT, INSERT ON summary_post, pickup TO board_writer;
