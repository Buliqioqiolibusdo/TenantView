# TenantView

[中文](README.md)

Enterprise assistant control plane: one install on a **shared host**, with a per-employee filesystem view. People get “my assistant.” The machine does not run one container, VM, or Gateway per person.

**TenantView** is the product and control plane (identity, HTTP, jobs, cron). **Warden** is the lock: a run sees only that employee’s `/profile`, company-wide read-only `/skills`, and department skills listed for them. Hermes (or another agent) starts **inside** that view and exits when the turn is done.

## When to use it

- You want a personal assistant for every employee without a resident sandbox / Docker / Gateway per person
- Personal files and memory stay invisible to others; company and department skills are shared read-only
- Short questions return in-band; longer work is accepted immediately with progress on disk; timed todos fire per employee

Isolation is **view-level** (other people’s paths do not exist). It is not a VM and not kernel-enforced tenancy.

## Layout

```
tenantview/     control plane and Warden
fsagent/        legacy package alias (`python3 -m fsagent` still works this release)
data/           default tenant disk (git holds fake-employee seeds)
deploy/         one app image + compose
tv              CLI (same as python3 -m tenantview)
tests/
```

## Run

Put secrets in `.env` (gitignored). Copy `.env.example`. The model gateway is OpenAI-compatible: `POST /v1/chat/completions`.

```bash
python3 -m pip install -e .
./tv -h
```

Employee id is always `-u`. Fake ids for local probes: `1886`, `1699`.

```bash
# Command inside that employee's Warden
./tv x -u 1886 -- cat workspace/marker.txt

# Isolation smoke tests
./tv probe

# Hermes inside the Warden
./tv h -u 1886 -m 'Read /profile/workspace/marker.txt'

# Control plane (default 127.0.0.1:8787)
./tv sv
# POST /v1/chat    X-Employee-Id binds identity (wins over JSON)
# POST /v1/jobs    202 Accepted; progress on that employee's disk
# GET  /v1/jobs    that employee only

# Production: one container; Warden still splits by employee
# (privileged; container uid must match the owner of data/)
bash deploy/smoke.sh
# docker compose -f deploy/compose.yml up --build
```

| Everyday | Short |
|---|---|
| `serve` | `sv` |
| `exec` | `x` |
| `hermes` | `h` |
| `chat` | `c` |
| `job` | `j` (`s` / `g` / `ls` / `c`) |
| `cron-tick` | `cron` |
| `skills-sync` | — |

`python3 -m fsagent` and `FSAGENT_*` still work this release; they go away next.

Gateway URL looks like `http://<host>:<port>/v1` (colon before the port). Default model name: `Qwen3.0`.

## Skills and Python deps

- **Company** `data/skills/` — read-only for everyone
- **Department** `data/dept/<dept>/skills/` — mounted only for departments listed in `data/org.json`
- **Personal** `data/profile/<id>/skills/` — writable by that employee; must not shadow company/department names
- Compose with packs (`kind: pack` + `uses`); do not copy skill trees
- Shared `uv` env for company/department Python deps: `./tv skills-sync`. The jail mounts it read-only. Do not `pip install` per employee.

## Non-goals

- No claim of VM- or kernel-class isolation
- No default of one container or Gateway per employee
- No real SSO in this repo; fake employee ids are enough to try it
- No public skill marketplace or publish-approval workflow (publish by updating the disk from the control plane)
