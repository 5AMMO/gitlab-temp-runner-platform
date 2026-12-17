# Runbook: troubleshooting, operations, acceptance tests

## 1. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Trigger returns `400` | `workflow:rules` rejected it: ref not protected, `ACTION` missing, `CI_DEBUG_TRACE` set | use `ref=main`; protect `main`; check variable names |
| Trigger returns `401/404` | wrong/expired trigger token or project id | recreate token as the service account |
| Pipeline created but jobs "stuck" / pending | no online runner with tag `tf-lifecycle` for this project | check the permanent runner, its tags, and that it is enabled for the project |
| `register:open` `VALIDATION ERROR: ... not in config/allowed-scopes.json` | scope not allow-listed | add via merge request |
| `register:open` `CONFLICT: quota reached` | `max_active_deployments` | destroy something or raise the limit in `config/platform.json` (MR) |
| `plan`/`apply`: `403 Forbidden` creating the runner | service account lacks the required role on the scope, or PAT lacks `create_runner`, or runner creation disabled for the group/instance | checkpoint 2 |
| `Error acquiring the state lock` | concurrent run, or stale lock after a killed job | wait; if stale: `curl -X DELETE -H "PRIVATE-TOKEN: <MAINTAINER-PAT>" "<GITLAB_URL>/api/v4/projects/<id>/terraform/state/tmp-runner-<ID>/lock"` (or *Operate > Terraform states > Actions > Unlock*) |
| `Backend initialization required` / http backend 401 | `CI_JOB_TOKEN` not accepted for state | pipeline user must be Maintainer; else set `TF_STATE_USER`/`TF_STATE_PASSWORD` to a project access token (Maintainer, `api`) in the CI variables and pass it in `common.sh` |
| Docker over SSH fails (`dial-stdio`, `connection closed`) | forced command / `docker` not in sshd's PATH / `from=` mismatch / host key | `ssh -vvv -F <ssh_config> svc-tf-docker@<RHEL_HOST>`; check `/var/log/secure`; verify `/usr/bin/docker`; fallback: change the `authorized_keys` options to `from="<ip>",restrict` (drop `command=`) |
| `Host key verification failed` | wrong `RHEL_SSH_KNOWN_HOSTS` | `ssh-keyscan -t ed25519 <RHEL_HOST>` and update the CI file variable |
| `docker_container` create fails: *error copying to container / path in volume* | upload into a path covered by the named volume | **fallback:** in `modules/runner-container/main.tf` remove the `volumes { volume_name... }` block and the `docker_volume.config` resource (config then lives in the container layer, restored by Terraform on replacement); or mount a host directory instead (`host_path = /srv/gl-runner/<id>`, then create it first) |
| Manager restarts / `permission denied` on `/var/run/docker.sock` | SELinux, or socket group | `ausearch -m avc -ts recent \| audit2why`; set `manager_security_opts = ["no-new-privileges:true","label=type:container_runtime_t"]`; last resort `label=disable` (documented risk) |
| Runner container healthy but **offline** in GitLab | token/URL wrong, GitLab unreachable from the RHEL host, runner version far from GitLab | `docker logs gl-runner-<id>`; test `curl -I <GITLAB_URL>` from the host; align `runner_image_tag` with GitLab minor |
| Jobs on the new runner fail pulling images | no egress/registry mirror/rate limit | open flow 5 or set `runner_image_repository`/job images to the mirror |
| `all predefined address pools have been fully subnetted` | too many Docker networks | `default-address-pools` in `daemon.json` (host/README.md), restart Docker |
| `terraform destroy` error: network has active endpoints | orphan job containers | automatic retry after `cleanup-orphans.sh`; manual: `docker rm -f $(docker ps -aq --filter network=gl-runner-<id>-jobs)` |
| Record `destroy_failed` | see the destroy job log, notification link | fix cause; next hourly scan retries; or run `ACTION=destroy` manually |
| Record stuck in `provisioning` | pipeline killed | automatic reconcile after 90 min; or destroy manually |
| `terraform fmt -check` fails in MR | whitespace | `terraform fmt -recursive` |
| Environment API 403/404 with job token | job token not accepted for that endpoint in your version | set CI variable `REGISTRY_TOKEN` (project access token, Maintainer, `api`) - `glrunner.py` then uses `PRIVATE-TOKEN` |
| Orchestrator: `PKIX path building failed` | GitLab CA not trusted | Control Center > Certificates > import |
| Orchestrator: `Cannot find function createRequest` | `restHost` object is not a `REST:RESTHost` | the action found the wrong object; check the REST host name/type |
| Service Broker form drop-down empty | action error (token, CA) or form value source mis-bound | run the action in Orchestrator and read its log |

## 2. Operational procedures
**List deployments:** `CI_API_V4_URL=... CI_PROJECT_ID=... REGISTRY_TOKEN=<PAT> python3 scripts/glrunner.py registry-list --states available`
**Destroy manually (operator):** *Build > Pipelines > New pipeline* on `main` with variables `ACTION=destroy`, `DEPLOYMENT_ID=tr-xxxxxxxx`, `DESTROY_REASON=admin`, `REQUESTER=<you>` (protected ref required).
**Force an expiry scan now:** *Build > Pipeline schedules > Play*.
**Orphan purge of a deployment (host):** `bash scripts/cleanup-orphans.sh tr-xxxxxxxx` (needs the ssh env of `common.sh`).
**Rotate secrets:** create the new PAT/trigger/read token, update the CI variable or Orchestrator attribute, revoke the old; for the SSH key replace both `authorized_keys` and the CI file variable.
**Upgrade the runner image:** change `TF_VAR_runner_image_tag`. Existing deployments keep their image (Terraform replaces the container on the next apply to that state, which does not happen for finished deployments) - the 30-day lifetime makes rolling upgrades unnecessary.
**Provider mirror (air-gapped):** configure `provider_installation { filesystem_mirror {...} }` in the permanent runner user's `~/.terraformrc` and mirror `gitlabhq/gitlab`, `kreuzwerker/docker`, `hashicorp/time` with `terraform providers mirror`.
**Break-glass when GitLab Environments are unavailable:** destroy via `scripts/poc.sh destroy` with `DEPLOYMENT_ID` (uses the state only).

## 3. Acceptance tests (run after Phase 9; record evidence)

| ID | Test | Expected |
|---|---|---|
| AT-01 | Request a runner via Service Broker (project scope, tags `docker,it`) | request completes < 10 min; outputs show id and `expiresAt` ~ now+30 d; runner online with the tags and scope; env record `active` |
| AT-02 | Run a job with tag `it` in the target project | runs on the temporary runner in a container on the RHEL host; memory/CPU limits applied |
| AT-03 | Run a job with tag `tf-lifecycle` in the target project | stays pending; never executes on the temporary runner; permanent runner not available to that project |
| AT-04 | Request with reserved tag / scope outside allow-list / `LIFETIME_DAYS=31` | rejected (Orchestrator and pipeline); nothing created |
| AT-05 | Two simultaneous requests | two states, two runners, no lock contention; ids differ |
| AT-06 | Early delete by owner | pipeline green; runner gone from GitLab; container/network/volume gone; state deleted; record `destroyed` + stopped |
| AT-07 | Early delete by another user (non-operator) | rejected in workflow; pipeline also rejects `reason=user` for foreign owner |
| AT-08 | Expiry: set `expires_at` to the past (Checkpoint 9) | next scan destroys it; audit has `destroy_started`/`destroyed` |
| AT-09 | Failure injection during apply (invalid `runner_image_tag`) | `rollback:terraform` runs, partial resources removed, record `destroyed`/`failed`; workflow reports failure with pipeline URL; no leaked runner in GitLab |
| AT-10 | Failure injection during destroy (block SSH), then restore | `destroy_failed` + notification; next scan completes it |
| AT-11 | Concurrency: two destroys for one id | second waits (resource group) then "already destroyed" |
| AT-12 | Secret scan: search all job logs, artifacts, workflow run logs, Service Broker outputs, `docker inspect`, `terraform output -json` for `glrt-`, the PAT and trigger token | no match |
| AT-13 | Permanent runner untouched: after AT-06/AT-08 the permanent runner is online, tags unchanged, no changes in its config | pass |
| AT-14 | 20+ deployments quota | the 21st request is refused with the quota message; host memory stays within the planned envelope |
