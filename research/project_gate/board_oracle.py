"""Independent predictions for eight follow-up schedules, outside the original 16."""

# source case, final point read, conditional SQLite write. Only stable is eligible.
EXPECTED = {
    "ordinary": ("stable", "current", "current"),
    "returned": ("untracked", "wrong", "stop"),
    "before": ("late", "stop", "stop"),
    "after": ("late", "wrong", "stop"),
    "gap": ("untracked", "wrong", "review"),
    "tail": ("late", "wrong", "review"),
    "unknown": ("stable", "current", "review"),
    "silent": ("untracked", "wrong", "wrong"),
}
