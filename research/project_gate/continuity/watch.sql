-- Disposable Project fixture only. Every watch exists before the task is first read.
CREATE TABLE shift_watch (
    job_id integer PRIMARY KEY,
    task_id integer NOT NULL,
    actor_id integer NOT NULL,
    project_id integer NOT NULL,
    recipient text NOT NULL,
    revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
    ended text CHECK (ended IN ('removed', 'project', 'canceled', 'inactive', 'deleted'))
);
CREATE INDEX shift_task ON shift_watch (task_id, actor_id);
CREATE TABLE shift_board (
    job_id integer PRIMARY KEY REFERENCES shift_watch,
    state text NOT NULL,
    date_deadline timestamp without time zone NOT NULL
);

-- A watch follows one assignee. Editing someone else's membership or a personal
-- stage cannot end this request. Re-adding the original assignee never clears ended.
CREATE FUNCTION shift_membership() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND (OLD.task_id, OLD.user_id) IS NOT DISTINCT FROM
                            (NEW.task_id, NEW.user_id) THEN
        RETURN NULL;
    END IF;
    IF TG_OP <> 'INSERT' THEN
        UPDATE shift_watch SET revision = revision + 1, ended = coalesce(ended, 'removed')
            WHERE task_id = OLD.task_id AND actor_id = OLD.user_id;
    END IF;
    IF TG_OP <> 'DELETE' THEN
        UPDATE shift_watch SET revision = revision + 1
            WHERE task_id = NEW.task_id AND actor_id = NEW.user_id;
    END IF;
    RETURN NULL;
END;
$$;
CREATE TRIGGER shift_membership_change
AFTER INSERT OR DELETE OR UPDATE OF task_id, user_id ON project_task_user_rel
FOR EACH ROW EXECUTE FUNCTION shift_membership();

CREATE FUNCTION shift_task_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        UPDATE shift_watch SET revision = revision + 1, ended = coalesce(ended, 'deleted')
            WHERE task_id = OLD.id;
    ELSIF (OLD.project_id, OLD.state, OLD.date_deadline, OLD.active) IS DISTINCT FROM
          (NEW.project_id, NEW.state, NEW.date_deadline, NEW.active) THEN
        UPDATE shift_watch SET revision = revision + 1,
            ended = coalesce(ended, CASE
                WHEN NEW.project_id IS DISTINCT FROM project_id THEN 'project'
                WHEN NEW.state = '1_canceled' THEN 'canceled'
                WHEN NEW.active IS NOT TRUE THEN 'inactive'
            END)
            WHERE task_id = OLD.id;
    END IF;
    RETURN NULL;
END;
$$;
CREATE TRIGGER shift_task_update
AFTER DELETE OR UPDATE OF project_id, state, date_deadline, active ON project_task
FOR EACH ROW EXECUTE FUNCTION shift_task_change();
