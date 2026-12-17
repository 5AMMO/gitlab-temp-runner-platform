# Assumptions, unverified items, limitations

## 1. What was and was not executed while this repository was produced
| Check | Result |
|---|---|
| `scripts/glrunner.py` unit + mock-GitLab-server tests (`python3 -m unittest discover -s scripts/tests`) | **18 tests pass** (validation, expiry rules, child-pipeline generation, registry lifecycle, quota, audit upload, state delete) |
| Shell scripts `bash -n` | pass |
| `.gitlab-ci.yml` + `ci/*.yml` parsed as YAML (GitLab `!reference` tags tolerated) | pass - **not** linted by GitLab (use **Build > Pipeline editor > Validate** / CI Lint) |
| Orchestrator actions: JS syntax; `validateRunnerRequest` behaviour with stubs | pass - **not** run in Orchestrator |
| `terraform validate/plan/apply`, Docker, GitLab, Aria | **not executed** (no Terraform binary, GitLab, RHEL or Aria in the authoring environment). HCL was written against the provider documentation; expect to run `terraform fmt -recursive` and fix small findings at Phase 3.3 |

## 2. Assumptions (change them and parts of the design change)
| # | Assumption | Impact if wrong |
|---|---|---|
| A1 | GitLab is a currently supported version using runner authentication tokens (introduced 16.0; registration tokens disabled by default since 17.0). Provider `~> 19.6` is pinned because it is current (2026-12-17); GitLab docs say provider/server compatibility cannot be inferred | pin an older provider major in `versions.tf` and re-test `gitlab_user_runner` |
| A2 | Permanent runner uses the **shell executor**, has Terraform >= 1.5, git, python3 >= 3.6, ssh client, docker CLI client, outbound HTTPS to the provider registry (or a mirror) | install the missing tools; with a docker executor you must bake the tools into an image and change how the SSH shim/PATH works |
| A3 | One RHEL host, one Docker daemon, dedicated to temporary runners | shared host = no isolation (GitLab's own docs warn about this) |
| A4 | Code-owner approvals are available (GitLab Premium). In Free, restrict push/merge to Maintainers and review manually | weaker review gate |
| A5 | The service account may create runners on every allow-listed scope. The current GitLab API page says Owner for group/project; older docs said Maintainer for projects | checkpoint 2 decides the role to grant (least that works) |
| A6 | `CI_JOB_TOKEN` can write the Terraform state when the pipeline user is Maintainer (docs use `gitlab-ci-token` + job token for state data source and delete; the job-token allow-list table does not list the state API) and can use the Environments and generic Packages APIs (both listed) | if refused: use a project access token (Maintainer, `api`) as `TF_STATE_PASSWORD`/`REGISTRY_TOKEN` |
| A7 | The trigger-token pipeline is attributed to the service account that created the token (the docs only say it "impersonates a user's project access") and the project setting *Minimum role to use pipeline variables* does not block trigger-API variables | checkpoint 6 verifies; adjust setting / token owner |
| A8 | `docker_container.upload` can write into a path covered by a mounted named volume while the container is created-but-not-started | fallback in RUNBOOK (drop the config volume or use a bind mount) |
| A9 | The runner honours `[runners.docker.container_labels]` (used only for orphan cleanup by label; cleanup also selects by network) | cleanup falls back to the network filter automatically |
| A10 | SELinux enforcing allows the manager to use the socket, possibly with `label=type:container_runtime_t` | `manager_security_opts`; `audit2why` in RUNBOOK |
| A11 | Aria exposes the requesting user as `__metadata_userName` in the workflow context and the REST host type id is `REST:RESTHost` | see docs/ORCHESTRATOR.md checkpoints; fails closed |
| A12 | Environment description holds the compact JSON (< 1 KB) and `search` for `tmp-runner` (>= 3 chars) works with pagination | very large fleets: add a different index; the registry code is isolated in `glrunner.py` |
| A13 | A forced-command SSH key (`docker system dial-stdio`) works for your Docker version | RUNBOOK fallback: allow plain commands for the key, keep `from=` and `restrict` |

## 3. Architectural limitations (accepted)
1. **Docker socket = root on the host.** Anyone who can submit jobs to a temporary runner can plausibly gain host root. Isolation here is quota + network per runner, not a sandbox. Mitigations: dedicated host, scope allow-list, `ref_protected`,
   `allowed_images`, dropped capabilities, no privileged mode. A real boundary needs rootless Docker/Podman or VM-based runners (out of scope: "no additional servers").
2. **Token in Terraform state.** `gitlab_user_runner.token` is stored in state (sensitive, not importable). Mitigated by per-deployment states, Maintainer-only write, state deletion at destroy, and the registry never holding it. Docker provider arguments `env`/`upload.content` are not schema-sensitive: the design relies on Terraform propagating sensitivity from `gitlab_user_runner.token` (checkpoint 4 proves plan output and `docker inspect` stay clean).
3. **No Aria deployment object.** A workflow catalogue item cannot carry a lease or Day-2 actions; expiry/deletion are GitLab-driven. (Alternative: custom resource, see ORCHESTRATOR.md section 9.)
4. **30 days start when the manager container is healthy and the runner is online**, not at request time. The Terraform `expires_at` is authoritative.
5. **Expiry granularity** = schedule interval (hourly by default) + destroy time.
6. **Single permanent runner = single point of failure** for provisioning and expiry; overdue expiry is caught up by the next scan. Add a second permanent runner with the same tag for HA (all state is in GitLab).
7. **Provider gaps:** no `pids_limit`/`nano_cpus`/`cap_drop` argument in the Docker provider (use `capabilities`, `cpus`, host-level limits). `gitlab_user_runner` offers no expiry for the authentication token itself (instance token-expiry settings apply).
8. **Job containers are not Terraform resources** (created by the runner). They are cleaned by the executor, and orphans by `cleanup-orphans.sh`.
9. **Terraform licence/CI templates:** BSL binary; GitLab no longer ships Terraform templates -> plain CLI here; OpenTofu is a drop-in.
10. **Pipeline variables are visible** to project members; only non-secret request data is passed.
11. **Environments as registry** couples the record to a GitLab feature not designed as a database. The abstraction (`registry_*` functions) is small and replaceable.
12. **No quota per user/team** yet - only a global active-deployment cap (extension point documented in the guide).
13. **No extension/renewal** workflow (requirement says maximum 30 days).

## 4. Imperative steps (outside Terraform) and why
| Step | Where | Why it is not a Terraform resource |
|---|---|---|
| Input validation, allow-list, quota, duplicate id | `glrunner.py env/registry-create` | Policy checks must run **before** Terraform and against untrusted trigger variables; Terraform validation cannot read the registry |
| Deployment record (Environment) create/update/stop/delete | `glrunner.py registry-*` | Used for scheduling and UI/Orchestrator read access. The GitLab provider documentation reviewed here lists no resource that models this record; a state-only approach would require reading every state (which contains the runner token) to find expired ones |
| Wait for runner `online` | `glrunner.py verify-runner` | Runtime health, not desired state (`wait=true` only proves the container is healthy) |
| Expiry scan, child pipeline generation | `glrunner.py scan-expired` | Time-based decision across all deployments |
| Orphan job-container/volume removal | `cleanup-orphans.sh` (docker CLI) | Created at run time by the runner, therefore not in state |
| Terraform state deletion after destroy | `glrunner.py delete-state` | State is not removed by `terraform destroy` itself |
| Audit upload | `glrunner.py audit` | Evidence store, not infrastructure |
Everything that *creates or destroys infrastructure* (GitLab runner, container, network, volume, image reference, expiry clock) is Terraform. **Unregistering** is `terraform destroy` of `gitlab_user_runner` (runner delete API) - no `gitlab-runner unregister` call.

## 5. How the permanent runner is protected from the temporary lifecycle
* Lifecycle jobs require tag `tf-lifecycle`; the allow-listed scopes exclude the platform project; tags with reserved prefixes (`tf-lifecycle`, `lifecycle`, `permanent`, `platform`) are rejected in Orchestrator **and** in the pipeline; temp runners are `run_untagged=false` unless explicitly requested.
* Terraform states are per deployment; a destroy can only see the resources of that state (the permanent runner is in none).
* Docker objects are always named `gl-runner-<id>-*`; cleanup selects by that network/label only, never `prune`.
* The platform project has instance and group runners disabled.
