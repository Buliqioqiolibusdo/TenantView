# data/ — default tenant disk

TenantView treats this directory as the shared host tree. Each Warden sees `/profile` (this employee), read-only company `/skills`, and read-only department trees listed for that employee in `org.json`.

```
data/
  skills/                 # company skills (RO in every Warden)
  dept/{dept}/skills/     # department skills (RO; only if org.json says so)
  org.json                # control-plane: employee → departments; not inside a Warden
  runtime/python/        # shared uv env (lock + .venv); RO in Warden; not per-user
  profile/{employee-id}/  # one employee
    skills/               # personal skills (RW); must not shadow company/dept names
    workspace/            # job files (RW)
    memory/               # MEMORY.md
    harness/              # Hermes home (runtime; not in git)
    jobs/                 # long tasks (runtime; not in git)
    sessions/             # Python chat jsonl (runtime; not in git)
  cron.json               # control-plane allowlist; not inside a Warden
```

The files in git are **seeds** for local probes (fake employees `1886` / `1699`). Hermes state, jobs, `.venv`, and probe leftovers stay untracked.

Override the location with `TENANTVIEW_DATA`. Production bind-mounts this directory (or a copy) at `/data` in the app image.
