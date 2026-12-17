# Temporary GitLab Runner self-service platform

Aria Automation Service Broker -> Aria Orchestrator -> GitLab pipeline on the **permanent** runner -> Terraform creates a
**temporary GitLab Runner** (runner identity in GitLab + a Docker container on the RHEL host) that is destroyed automatically 30 days
after provisioning, or earlier on request.

Start with `docs/IMPLEMENTATION-GUIDE.md` (phases 0-10 with commands, expected results and checkpoints).

| Read | Purpose |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | components, Mermaid architecture / sequence / state diagrams, trust boundaries, secret handling |
| [docs/IMPLEMENTATION-GUIDE.md](docs/IMPLEMENTATION-GUIDE.md) | the roadmap, firewall, accounts, verified-versus-assumed facts, every checkpoint |
| [docs/ORCHESTRATOR.md](docs/ORCHESTRATOR.md) | Orchestrator + Service Broker build, API request/response examples |
| [docs/ASSUMPTIONS-AND-LIMITATIONS.md](docs/ASSUMPTIONS-AND-LIMITATIONS.md) | what was not verified, imperative steps and why, limitations |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | troubleshooting, operations, acceptance tests AT-01..14 |

## Repository map (where each file belongs)
```
.gitlab-ci.yml            pipeline entry: workflow rules (who may start what)           -> repo root
ci/common.yml             stages, .lifecycle-job (tag tf-lifecycle), rule fragments
ci/validate.yml           fmt/validate/tests on MR and main
ci/provision.yml          register -> plan -> apply (+ rollback on failure)
ci/destroy.yml            destroy job (user/admin/expiry/reconcile)
ci/expire.yml             hourly scan -> generated child pipeline -> housekeeping
config/platform.json      quotas, lifetime max, tag rules, timeouts (change by merge request)
config/allowed-scopes.json  projects/groups that may receive a runner (change by merge request)
CODEOWNERS  .gitignore
terraform/                root module + modules/{runner-identity,runner-container,lifetime}
scripts/glrunner.py       validation, registry, expiry scan, audit  (stdlib python, tested)
scripts/lib/common.sh     ssh shim, http backend env, helpers (never enables xtrace)
scripts/pipeline/*.sh     one script per pipeline job
scripts/cleanup-orphans.sh  removes leftover job containers of ONE deployment
scripts/poc.sh, poc.env.example   Phase 4 manual proof of concept
scripts/tests/            unit + mock-server tests
host/                     RHEL bootstrap, daemon.json, SSH hardening notes
orchestrator/actions/*.js Orchestrator actions (ES5)        orchestrator/workflows/*.md  workflow designs + scriptable tasks
```

## Verify locally
```powershell
python -I -m unittest discover -s scripts/tests -v     # 18 tests, no network
```
Everything else is verified step by step by the checkpoints in the guide (this repository was written without access to your GitLab, Aria or RHEL systems).

## Placeholders to replace
`<GITLAB_URL>`, `<RHEL_HOST>`, `<PERM_RUNNER_IP>`, `<PLATFORM_GROUP>`, `<SECURITY-GROUP>` (CODEOWNERS), project/group ids in
`config/allowed-scopes.json`, `runner_image_tag`, `daemon.json` address pool, all token/key values (CI variables or Aria config element only).
No credential is stored in this repository.
