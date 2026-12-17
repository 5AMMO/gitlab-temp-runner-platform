# Implementation guide

Work through the phases **in order**. Every phase ends with a *checkpoint*: do not continue until it passes.
Placeholders look like `<PLACEHOLDER>`; nothing in this repository contains a real credential.

Phases 0-4 = proof of concept (one working runner, by hand). Phase 5-6 = isolated state + GitLab pipelines.
Phase 7-8 = Aria. Phase 9 = expiry. Phase 10 = hardening and acceptance.

## Phase 0 - Prerequisites, names, firewall, accounts

### 0.1 Placeholders used in this guide
| Placeholder | Example | Meaning |
|---|---|---|
| `<GITLAB_URL>` | `https://gitlab.example.com` | self-managed GitLab base URL |
| `<PLATFORM_GROUP>` / project `runner-platform` | `platform/runner-platform` | the repository created from this directory |
| `<RHEL_HOST>` | `rhel-docker-01.example.com` | existing RHEL server for the containers |
| `<PERM_RUNNER_IP>` | `10.10.1.20` | permanent runner address |
| `<VRO_FQDN>` / `<VRA_FQDN>` | | Aria Orchestrator / Automation |
| `svc-runner-platform` | | the single service account of the platform |

### 0.2 Software on the permanent runner (shell executor, tag `tf-lifecycle`)
`terraform >= 1.5` (already installed), `git`, `python3 >= 3.6`, `openssh-clients` (`ssh`), and the **docker CLI client only**
(`docker-ce-cli`, no daemon) for the orphan-cleanup step. `curl`/`jq` are handy for the checkpoints. The runner user is `gitlab-runner`.
Terraform's licence is BSL; OpenTofu is a drop-in alternative (replace the binary name in `scripts/lib/common.sh`). GitLab no longer distributes
its Terraform CI templates/images, which is why this repository calls the `terraform` binary directly.

### 0.3 Network flows (firewall requests)
| # | Source | Destination | Port | Why |
|---|---|---|---|---|
| 1 | Permanent runner | `<GITLAB_URL>` | 443 | job polling, state backend, API (already open) |
| 2 | Permanent runner | `<RHEL_HOST>` | 22/tcp | Docker API over SSH (or 2376/tcp for mTLS instead) |
| 3 | Permanent runner | `registry.terraform.io`, `releases.hashicorp.com` | 443 | provider download (or an internal mirror - see runbook) |
| 4 | `<RHEL_HOST>` | `<GITLAB_URL>` | 443 | temporary runners poll GitLab |
| 5 | `<RHEL_HOST>` | Docker Hub or your registry mirror | 443 | `gitlab/gitlab-runner` and job images |
| 6 | Orchestrator (`<VRO_FQDN>`) | `<GITLAB_URL>` | 443 | trigger + poll |
| 7 | (optional) monitoring | `<RHEL_HOST>` | 9100, 8080 | node-exporter / cAdvisor |
No flow from GitLab to Aria, and none from the internet to the RHEL host is required.

### 0.4 Accounts and permissions
| Identity | Where | Role / scope | Used for |
|---|---|---|---|
| `svc-runner-platform` (regular GitLab user, no admin) | GitLab | Maintainer on `runner-platform`; on each allowed scope: the role GitLab requires to create runners (current docs: **Owner** for group/project; older docs: Maintainer for projects - verify at checkpoint 2) | owner of the trigger token and of the schedule (state writes need Maintainer) |
| PAT `tf-runner-provisioner` | of `svc-runner-platform` | scopes `create_runner`, `manage_runner` only; expiry <= 1 year | `gitlab_user_runner` create/read/delete |
| Pipeline trigger token `aria-orchestrator` | project | creates pipelines in `runner-platform` only | Orchestrator |
| Project access token `orchestrator-read` | project | role **Reporter**, scope `read_api` | Orchestrator polling, reading records and the allow-list. Cannot read Terraform state (needs Developer) |
| `svc-tf-docker` | RHEL host | member of `docker`; SSH key restricted by `from=`, `restrict`, forced command | Docker API for Terraform and orphan cleanup |
| Aria service account (Orchestrator config element holds the tokens above) | Aria | none in GitLab | - |

---

## Phase 1 - RHEL container host

### 1.1 Docker versus Podman on RHEL - recommendation
| Aspect | Docker CE | Podman |
|---|---|---|
| Availability | Docker's own repo; Docker documents RHEL 8, 9 and 10 | In RHEL AppStream, vendor supported |
| GitLab Runner | Reference setup for the Docker executor and for running the runner as a container | GitLab documents "use Podman to run Docker commands" for the Docker executor via the Docker-compatible socket and says it validated Podman 5.8.2 (rootless and rootful). Limits: needs Podman >= 4.2; container links unsupported; resource limits (`memory`, `cpus`) only with cgroups v2; SELinux enforced (needs `/tmp` volume or label options); `FF_NETWORK_PER_BUILD` for services |
| Terraform `kreuzwerker/docker` v4.7.0 | Built against the Docker Engine API | **Its documentation makes no statement about Podman.** The Podman socket is "Docker-compatible" but behaviour differences (healthchecks, networks, upload/copy to created containers, labels) are unverified here |
| Remote access | `ssh://` + `docker system dial-stdio` or mTLS 2376 | socket is per-user for rootless (`/run/user/<uid>/podman/podman.sock`) - more moving parts for a shared automation account |

**Recommendation: Docker CE on a dedicated RHEL host.** It is the only combination in which every layer (runner image, Docker
executor, Terraform provider, remote access) is the documented, mainstream path. Choose Podman only if policy forbids a third-party
repository; then run the Phase 4 proof of concept *first* and treat any failure in `docker_container.upload`, `wait`/healthcheck or
network handling as a stop signal. The Terraform variable `docker_socket_path` already supports a Podman socket path.
Do not install `podman-docker` next to `docker-ce` (it provides a conflicting `/usr/bin/docker`); the bootstrap script removes it.

### 1.2 Install and harden
On the RHEL host, as root. Edit `host/daemon.json` first (the `default-address-pools` base must not overlap your corporate ranges).
```powershell
# from your workstation (PowerShell): copy the two files to the host
scp host/rhel-bootstrap.sh host/daemon.json <ADMIN>@<RHEL_HOST>:/tmp/
```
Generate the automation key pair (on the permanent runner as an admin; delete the private key after storing it in GitLab, Phase 2):
```bash
ssh-keygen -t ed25519 -N "" -C "tf-lifecycle@permanent-runner" -f ~/tf-docker
```
Then on the RHEL host:
```bash
sudo PERM_RUNNER_IP=<PERM_RUNNER_IP> SSH_PUBKEY="$(cat /tmp/tf-docker.pub)" bash /tmp/rhel-bootstrap.sh
```
The script: installs Docker CE from `https://download.docker.com/linux/rhel/docker-ce.repo`, removes `podman-docker`, installs
`daemon.json`, creates `svc-tf-docker` with a key limited by `from="<PERM_RUNNER_IP>",restrict,command="docker system dial-stdio"`,
adds an sshd `Match User` hardening drop-in and a firewalld rich rule. SELinux stays enforcing.

### 1.3 Checkpoint 1 (all from the permanent runner as user `gitlab-runner`)
```bash
# one-off ssh config so the docker CLI can find the key
mkdir -p ~/.ssh && chmod 700 ~/.ssh
cat >> ~/.ssh/config <<'EOF'
Host <RHEL_HOST>
  User svc-tf-docker
  IdentityFile ~/tf-docker
  IdentitiesOnly yes
EOF
ssh-keyscan -t ed25519 <RHEL_HOST> >> ~/.ssh/known_hosts
export DOCKER_HOST=ssh://svc-tf-docker@<RHEL_HOST>
docker version
docker run --rm hello-world
docker network create cp1 && docker network inspect cp1 --format '{{(index .IPAM.Config 0).Subnet}}' ; docker network rm cp1
```
Expected: `docker version` prints **Client** and **Server** sections (Server = the RHEL daemon); `hello-world` prints
"Hello from Docker!"; the subnet is a `/24` inside your `default-address-pools` base. A plain `ssh svc-tf-docker@<RHEL_HOST>` must **not**
give a shell. From any other IP the key must be refused. Remove the `Host` block from `~/.ssh/config` afterwards.
If `docker version` fails with `docker system dial-stdio` errors see RUNBOOK "Docker over SSH fails".

---

## Phase 2 - GitLab projects, authentication, protection, variables

### 2.1 Create the platform project and push this repository
1. GitLab: **New project > Create blank project**, name `runner-platform` in `<PLATFORM_GROUP>`, private, *without* README.
   Note its numeric **Project ID** (project overview, under the name).
2. Push this directory (it contains no secrets):
```powershell
cd E:\_CODING\ClaudeCode\gitlab-temp-runner-platform
git init -b main
git remote add origin <GITLAB_URL>/<PLATFORM_GROUP>/runner-platform.git
git add . ; git commit -m "Initial temporary runner platform"
git push -u origin main
```
(Pushing to an empty repository is allowed on `main` before protection is tightened - do that in 2.4.)

### 2.2 Service account and tokens
1. **Admin > Overview > Users > New user**: `svc-runner-platform` (regular user). Add it to `runner-platform` as **Maintainer**
   (**Manage > Members**) and to every project/group listed in `config/allowed-scopes.json` with the role needed to create runners.
2. Sign in as (or impersonate, **Admin > Users > svc-runner-platform > Impersonate**) the service account:
   **User settings > Access tokens > Add new token**: name `tf-runner-provisioner`, scopes `create_runner` + `manage_runner`, expiry <= 1 year.
   Copy it once into your password manager.
3. Still as the service account in the platform project: **Settings > CI/CD > Pipeline trigger tokens > Add new token**, description
   `aria-orchestrator`. Copy it once.
4. As a project Maintainer: **Settings > Access tokens > Add new token**: name `orchestrator-read`, role **Reporter**, scope `read_api`.
5. Store the three secrets for Phase 7 in the Aria vault/password manager; do not paste them anywhere else.

### 2.3 Permanent runner
In GitLab (**Admin > CI/CD > Runners**, or the project/group runner list) edit the permanent runner: tags `tf-lifecycle`, **Run untagged jobs: off**,
and make sure it is available to `runner-platform` only (project runner, or group runner on a group where only this project exists).
In the platform project: **Settings > CI/CD > Runners**: **turn off instance runners and group runners** so no other runner can ever pick up
lifecycle jobs. Trade-off: with the runner option *Protected* on, merge-request validation pipelines (unprotected refs) cannot run; keep it
off for the PoC and restrict who can push branches instead (Phase 10).

### 2.4 Protect the code
* **Settings > Repository > Branch rules > main**: allowed to push = *No one*, allowed to merge = Maintainers, **require code owner approval**
  (fill `CODEOWNERS`), force push off. (Older GitLab: *Protected branches*.)
* **Settings > CI/CD > General pipelines > Minimum role to use pipeline variables**: `maintainer` (or higher). Test in Checkpoint 6 that the
  trigger token still works with the value you choose - the docs list the trigger API among the ways to set pipeline variables but do not say
  against which user's role it is evaluated.
* **Settings > General > Visibility**: Private. **Settings > Packages and registries**: package registry enabled (audit trail).

### 2.5 CI/CD variables (Settings > CI/CD > Variables)
| Key | Type | Value | Protected | Visibility |
|---|---|---|---|---|
| `TF_VAR_gitlab_token` | Variable | the `tf-runner-provisioner` PAT | yes | **Masked and hidden** |
| `TF_VAR_runner_image_tag` | Variable | e.g. `alpine-v<RUNNER-VERSION>` matching your GitLab minor version | yes | visible |
| `DOCKER_HOST_URL` | Variable | `ssh://svc-tf-docker@<RHEL_HOST>:22` | yes | visible |
| `RHEL_SSH_PRIVATE_KEY` | **File** | content of `~/tf-docker` | yes | (files cannot be masked) |
| `RHEL_SSH_KNOWN_HOSTS` | **File** | output of `ssh-keyscan -t ed25519 <RHEL_HOST>` | yes | |
| `ALERT_WEBHOOK_URL` | Variable | optional Teams/Slack/ITSM webhook | yes | masked |
| `REGISTRY_TOKEN` | Variable | **leave unset**; only if the job token is rejected by the Environments API (see RUNBOOK) | yes | masked + hidden |
Delete the local private key copy: `shred -u ~/tf-docker`.
Masked values must be single-line, >= 8 characters and, with *Expand variable reference* on, limited to `A-Za-z0-9_:@-+.~=/` - GitLab PATs qualify.
Protected variables exist only on protected refs, which is why `main` is protected and why trigger pipelines are only honoured on protected refs.

### 2.6 Checkpoint 2 - prove the runner API works (nothing is created in Docker)
Use the provisioning PAT (do not echo it; read it into a variable):
```bash
read -rs PAT; export PAT
curl -sS -X POST "<GITLAB_URL>/api/v4/user/runners" -H "PRIVATE-TOKEN: $PAT" \
  --data "runner_type=project_type" --data "project_id=<ALLOWED_PROJECT_ID>" \
  --data "description=checkpoint2" --data "tag_list=checkpoint2" -o /tmp/cp2.json -w '%{http_code}\n'
python3 -c "import json;d=json.load(open('/tmp/cp2.json'));print('runner id', d['id'], 'token prefix', d['token'][:5])"
curl -sS -X DELETE "<GITLAB_URL>/api/v4/runners/$(python3 -c "import json;print(json.load(open('/tmp/cp2.json'))['id'])")" \
  -H "PRIVATE-TOKEN: $PAT" -w '%{http_code}\n'; shred -u /tmp/cp2.json; unset PAT
```
Expected: `201`, runner id, token prefix `glrt-`; then `204`. `403` on create = missing role on that project/group or runner creation disabled in
admin/group settings (names vary per version: look for the setting that allows creating runners) - fix before moving on.
`401` = wrong scope/expired PAT. Documented fields of the response: `id`, `token`, `token_expires_at`.

---

## Phase 3 - Terraform repository, providers, supported creation workflow

### 3.1 Repository layout (all files exist in this directory)
```
.gitlab-ci.yml            entry point, workflow rules        ci/*.yml            job definitions
CODEOWNERS  .gitignore    config/platform.json               config/allowed-scopes.json
terraform/                versions.tf backend.tf providers.tf variables.tf main.tf outputs.tf
  modules/runner-identity     gitlab_user_runner  (runner in GitLab, token)
  modules/runner-container    network, volume, image, manager container, config.toml template
  modules/lifetime            time_static + time_offset (expiry)
scripts/                  glrunner.py  lib/common.sh  pipeline/*.sh  cleanup-orphans.sh  poc.sh  tests/
orchestrator/             actions/*.js  workflows/*.md        host/  RHEL bootstrap       docs/
```
### 3.2 What was verified against official documentation (2026-12-17)
| Topic | Finding | Source |
|---|---|---|
| Runner creation API | `POST /user/runners` (token scope `create_runner`) with `runner_type` (`instance_type`/`group_type`/`project_type`), `group_id`, `project_id`, `description`, `paused`, `locked`, `run_untagged`, `tag_list`, `access_level` (`not_protected`/`ref_protected`), `maximum_timeout`, `maintenance_note`; response `id`, `token`, `token_expires_at`; the token cannot be retrieved again | docs.gitlab.com/api/users |
| Registration tokens | legacy; disabled by default from GitLab 17.0; `POST /runners` returns 410 when disabled; therefore **authentication-token flow only** | docs.gitlab.com/api/runners |
| Delete / read runner | `DELETE /runners/:id`, `GET /runners/:id` need token scope `manage_runner` (Maintainer/Owner of the runner's scope) | docs.gitlab.com/api/runners |
| Terraform GitLab provider | `gitlabhq/gitlab` **v19.6.0** (2026-11-20). Resource `gitlab_user_runner`: required `runner_type`; optional `access_level`, `description`, `group_id`, `locked`, `maintenance_note`, `maximum_timeout` (>= 600), `paused`, `project_id`, `tag_list` (set), `untagged`; computed `id`, `token` (**Sensitive**, "cannot be imported"); import by runner id supported. The registration-token resource `gitlab_runner` was removed in 19.0.0 (changelog summary) | provider docs + CHANGELOG |
| Provider vs GitLab version | provider docs: compatibility "cannot be inferred from the release version"; project/group access tokens or job tokens may hit permission errors, PAT/service account recommended | provider index |
| Terraform Docker provider | `kreuzwerker/docker` **v4.7.0** (2026-11-11). `docker_container`: `upload{file,content,permissions,...}`, `volumes{}`/`mounts{}`, `capabilities{add,drop}`, `memory`/`memory_swap` (MB), `cpus` (string), `healthcheck`, `wait`/`wait_timeout`, `labels{}`, `security_opts`, `stop_timeout`, `destroy_grace_seconds`. **No `pids_limit`, no `nano_cpus`, no top-level `cap_drop`** | provider docs |
| Sensitivity gap | in the Docker provider schema `env` and `upload.content` are **not** marked Sensitive. Terraform still redacts any argument derived from a sensitive value in plan output, and the state is protected - verified in checkpoint 4 | provider docs |
| GitLab-managed state | REST: GET/DELETE `/projects/:id/terraform/state/:name`, POST/DELETE `.../lock`. Read: Developer+; lock/write/delete: **Maintainer+**; CI usage `gitlab-ci-token` + `CI_JOB_TOKEN` shown in docs | docs.gitlab.com/user/infrastructure/iac/terraform_state |
| Terraform CI templates | GitLab "no longer distributes" them; OpenTofu CI component exists | iac docs |
| Docker on RHEL | RHEL 8, 9, 10 documented; repo `download.docker.com/linux/rhel/docker-ce.repo` | docs.docker.com |
| Podman + runner | documented as validated (5.8.2) with limits listed in 1.1 | runner Docker executor docs |
| Environments API (registry) | `POST/PUT/GET/DELETE /projects/:id/environments`, `description` field, list filters `name`, `search` (>= 3 chars), `states`; delete only when stopped; stop has `force` | docs.gitlab.com/api/environments |
| Job token reach | job-token allow-list in the docs includes Environments API (all), Packages API (all) and trigger-pipeline; **Terraform state is not in that list** although the state docs use `CI_JOB_TOKEN` | ci_job_token docs vs state docs |
Items that could **not** be verified are listed in `ASSUMPTIONS-AND-LIMITATIONS.md` and each has a checkpoint.

### 3.3 Initialise providers and commit the lock file
On any machine with Terraform that reaches the registry:
```bash
cd terraform
terraform init -backend=false
terraform fmt -recursive
terraform validate
terraform providers lock -platform=linux_amd64 -platform=windows_amd64
git add .terraform.lock.hcl . && git commit -m "Pin providers"
```
Expected: `Success! The configuration is valid.` The `fmt` step normalises whitespace in the files shipped here (they were written without
running Terraform). If your GitLab server is older than the provider major, pin the matching provider major in `versions.tf` (`~> 18.x`).

---

## Phase 4 - Proof of concept: one runner by hand

Goal: Terraform alone creates a registered, working runner container; the same code path as the pipeline, driven manually.

### 4.1 Run it
On the permanent runner as `gitlab-runner` (checked out repository, ssh key + known_hosts files present as in `poc.env`):
```bash
cp scripts/poc.env.example poc.env && chmod 600 poc.env      # then edit every <PLACEHOLDER>; *.env is git-ignored
bash scripts/poc.sh plan
bash scripts/poc.sh apply
```
`poc.env` uses your own PAT for the state backend; delete that PAT afterwards.

### 4.2 What the module does (read this once)
* **Runner identity**: `gitlab_user_runner` calls `POST /user/runners`; tags, scope (project or group), access level, job timeout and
  `locked=true` for project runners are set **in GitLab**, not in `config.toml` (the new workflow ignores them there).
* **Persistent configuration**: a named volume `gl-runner-<id>-config` is mounted on `/etc/gitlab-runner`; `config.toml` is **uploaded** into the
  container before it starts (rendered from `config.toml.tftpl` with `jsonencode`, mode 0600). The token never goes into `env`, so `docker inspect` does not show it.
  Hand-writing `config.toml` is valid; it replaces `gitlab-runner register`, which would need an imperative container step and would write the same file.
* **Executor**: `executor = "docker"`, `[runners.docker]` with a default image (mandatory), `privileged=false`, `network_mode` = the per-runner network,
  `memory`, `memory_swap`, `cpus`, optional `allowed_images`/`cap_drop`/`security_opt`, `limit = job_concurrency`, `container_labels`.
* **Manager container**: image `gitlab/gitlab-runner:<pinned tag>` (shared, `keep_locally`), memory/CPU limit, `no-new-privileges`,
  healthcheck `gitlab-runner list`, `wait=true`, json-file log rotation, `restart=unless-stopped`, socket mounted.
* **Unique naming**: everything is prefixed `gl-runner-<deployment_id>` (container, network, volume); the GitLab description is `tmp-runner <id> | <label>`.
* **Expiry**: `time_static` (after the container: root module `depends_on`) + `time_offset` (`offset_days`, max 30 by variable validation).

### 4.3 Checkpoint 4
```bash
export DOCKER_HOST=ssh://svc-tf-docker@<RHEL_HOST>      # with the ssh config from checkpoint 1
docker ps --filter label=tmp-runner.deployment-id=tr-00000001
docker inspect gl-runner-tr-00000001 --format '{{.Config.Env}}'
docker exec gl-runner-tr-00000001 ls -l /etc/gitlab-runner/config.toml
docker logs --tail 20 gl-runner-tr-00000001
```
Expected: the container is `Up ... (healthy)`; the `Env` list contains **no** `glrt-`; `config.toml` is `-rw-------` owned by root; the log shows the
runner polling without authentication errors. In GitLab (project > **Settings > CI/CD > Runners**) the runner `tmp-runner tr-00000001 | poc runner`
shows a green dot (online) with your tags. The `terraform plan` output showed `(sensitive value)` instead of the token and `(known after apply)`
for the token on create. Then run a job: in the target project add a job with `tags: [poc]` (`script: echo hello && id`) and verify it ran inside a container
created on the RHEL host (`docker ps -a` during the job shows a sibling container on network `gl-runner-tr-00000001-jobs`).
Check limits: `docker inspect <job container> --format '{{.HostConfig.Memory}} {{.HostConfig.NanoCpus}}'` equals the configured values.
Finally: `bash scripts/poc.sh destroy` - the runner disappears from GitLab, the container, volume and network disappear from the host, `docker image ls` still has the runner image.
If the first attempt fails see RUNBOOK; typical blockers: PAT scope, SELinux on the socket, config upload into the volume (fallback in RUNBOOK).

---

## Phase 5 - Isolated state, locking, metadata, expiry tracking

### 5.1 Why a shared state file must never be used
Each deployment is an *independent lifecycle*. In one shared state: (1) every apply/destroy takes the single lock, so two requests serialise or
fail; (2) a destroy plans against *all* runners - a mistaken variable set can destroy someone else's runner because Terraform would reconcile the
config (one deployment) against the state (many); (3) the blast radius of a corrupted/rolled back state is every runner;
(4) removing one deployment needs `-target`, which is unsupported as a routine workflow; (5) state read access to one means access to all runner tokens;
(6) it makes "delete this deployment's state after destroy" impossible, so state grows forever.
This design uses **one GitLab-managed state per deployment**: name `tmp-runner-<deployment_id>`, address
`<GITLAB_URL>/api/v4/projects/<id>/terraform/state/tmp-runner-<deployment_id>`, lock/unlock on the same URL + `/lock`
(`scripts/lib/common.sh: setup_backend`, configured only through `TF_HTTP_*` variables). Different ids never block each other; the same id
is serialised by GitLab's lock *and* by `resource_group: tmp-runner-$DEPLOYMENT_ID`.

### 5.2 Metadata and expiry tracking
* Terraform state outputs: `deployment_id`, `runner_id`, `provisioned_at`, `expires_at`, tags, scope, container/network names (never the token).
* The **deployment record** is JSON in the description of GitLab Environment `tmp-runner/<id>` (non-secret), created in stage `register`
  (status `provisioning`) and updated by `glrunner.py`; `terraform output -json` is merged in on success (`active`, `runner_id`, `expires_at`).
  Example: `{"deployment_id":"tr-0a1b2c3d","status":"active","requester":"jane.doe","scope_type":"project","scope_id":11111,"tags":["docker"],"expires_at":"2027-01-16T10:22:41Z","runner_id":4711,...}`.
  Why an Environment: it is listed by one documented REST call, reachable with the job token and a read-only token, visible in **Operate > Environments**,
  needs no extra system and can hold state transitions. Limitation: the description is free text, so schema discipline lives in `glrunner.py`.
* Destroyed records are *stopped* (kept 90 days for audit queries, then removed by housekeeping); an audit JSON per event is uploaded to the generic package
  `tmp-runner-audit/<id>` and kept as a 1-year job artifact.

### 5.3 Checkpoint 5
Create two states and prove independence:
```bash
# in <GITLAB_URL>: runner-platform > Operate > Terraform states  (name may differ by version)
bash scripts/poc.sh apply                     # tr-00000001
sed -i 's/tr-00000001/tr-00000002/' poc.env && bash scripts/poc.sh apply
```
Expected: two states `tmp-runner-tr-00000001` and `-00000002`, two runners, two containers/networks/volumes. Destroying one leaves the other untouched.
Lock test: run `terraform apply` for tr-00000002 and, while it runs, `bash scripts/poc.sh plan` for the same id -> the second waits/fails with "Error acquiring the state lock".
Destroy both with `poc.sh destroy`.

---

## Phase 6 - GitLab CI/CD pipelines

Files: `.gitlab-ci.yml` (workflow rules), `ci/common.yml` (stages, `.lifecycle-job`, rule fragments), `ci/validate.yml`, `ci/provision.yml`, `ci/destroy.yml`, `ci/expire.yml`.

| Job | Stage | When | Does |
|---|---|---|---|
| `validate:terraform` | validate | MR, push to main | python tests, JSON check, `terraform fmt -check`, `init -backend=false`, `validate` (no secrets used) |
| `register:open` | register | trigger/web ACTION=apply | strict input validation (`glrunner.py`), duplicate-id + quota check, record `provisioning` |
| `plan:terraform` | plan | same | `terraform plan` (no plan artifact: plan files can contain provider config incl. the PAT) |
| `apply:terraform` | apply | same | `terraform apply`, `verify-runner` (online), record `active` + `expires_at`, audit |
| `rollback:terraform` | rollback | `when: on_failure` | only if the record belongs to **this** pipeline: mark `failed`, destroy partial resources, notify |
| `destroy:deployment` | destroy | trigger/web ACTION=destroy | `destroy.sh` (owner check for `user`, idempotent, retry after orphan cleanup, state deleted, record `destroyed`) |
| `expire:scan` / `expire:run` / `expire:housekeeping` | expire* | hourly schedule | Phase 9 |
All of them extend `.lifecycle-job` -> `tags: [tf-lifecycle]`, `interruptible: false`, 1-year audit artifacts. Child pipelines for expiry run the
same `destroy.sh`. Trigger bridge jobs do not execute on any runner. `workflow:rules` refuses `CI_DEBUG_TRACE` and any trigger pipeline on an unprotected ref.

### Checkpoint 6 - drive it from curl before Aria exists
1. Push to `main` via merge request: `validate:terraform` runs on the permanent runner (green).
2. Add `config/allowed-scopes.json` real ids (merge request, code owner approval).
3. Trigger:
```bash
read -rs TRIGGER_TOKEN; export TRIGGER_TOKEN
curl -sS -X POST "<GITLAB_URL>/api/v4/projects/<PLATFORM_PROJECT_ID>/trigger/pipeline" \
  --form token="$TRIGGER_TOKEN" --form ref=main \
  --form "variables[ACTION]=apply" --form "variables[DEPLOYMENT_ID]=tr-0a1b2c3d" \
  --form "variables[SCOPE_TYPE]=project" --form "variables[SCOPE_ID]=<ALLOWED_PROJECT_ID>" \
  --form "variables[RUNNER_TAGS]=docker,build" --form "variables[RUNNER_LABEL]=team a builds" \
  --form "variables[ACCESS_LEVEL]=not_protected" --form "variables[REQUESTER]=jane.doe" \
  --form "variables[REQUEST_ID]=manual-1"
unset TRIGGER_TOKEN
```
Expected: HTTP 201 with `id`, `web_url`, `status`, `source":"trigger"`. Open `web_url`: stages register -> plan -> apply all green on the permanent runner;
**Operate > Environments** shows `tmp-runner/tr-0a1b2c3d`; its description has `"status":"active"` and an `expires_at` 30 days ahead; the runner is online.
Check **Triggered by**: it must be the service account; if not, recreate the trigger token while signed in as the service account. Also check that job
logs contain no `glrt-` and no PAT (search the log).
Negative tests (each must fail in `register:open` with `VALIDATION ERROR` and create nothing): `SCOPE_ID` not in the allow-list; `RUNNER_TAGS=tf-lifecycle`;
`DEPLOYMENT_ID=tr-0a1b2c3d` again (conflict); `LIFETIME_DAYS=45`. Then destroy it:
`variables[ACTION]=destroy`, `DEPLOYMENT_ID`, `REQUESTER=jane.doe`, `DESTROY_REASON=user` -> record `destroyed`, runner gone, state gone.

---

## Phase 7 - Aria Orchestrator workflow
Detailed in `docs/ORCHESTRATOR.md` (configuration element, REST host, certificate import, actions, both workflows, API examples). Checkpoint 7: run
workflow 1 from the Orchestrator client with a test scope and see the same result as checkpoint 6, with outputs `deploymentId`, `expiresAt`, `pipelineUrl` and
no secret in the workflow run log; run workflow 2 and see the deployment destroyed.

## Phase 8 - Service Broker publication
Detailed in `docs/ORCHESTRATOR.md` (content source, release, form, content-sharing policy, request tracking). Checkpoint 8: a non-admin test user requests the item
and sees it completed with the outputs; the same user cannot see the operator deletion item.

---

## Phase 9 - Automatic expiry, concurrency, retries, reconciliation, audit, manual deletion

### 9.1 Schedule
As `svc-runner-platform`: **Build > Pipeline schedules > New schedule**: description `Temporary runner expiry`, interval pattern `7 * * * *`
(hourly; tune), timezone `UTC`, target branch `main`, variable `SCHEDULE_KIND` = `expiry`. Schedules run with their owner's permissions, so the schedule
must be owned by the service account (Maintainer; protected variables are available because the ref is protected).

### 9.2 How expiry works
1. `expire:scan` (permanent runner) lists all `tmp-runner/*` environments in state *available* and applies the rules in `scan_targets()`:
   `active` and `expires_at <= now` -> **expired**; `provisioning` older than 90 min, `failed`, `destroy_failed`, `destroying` older than 120 min -> **reconcile**
   (timestamps that cannot be parsed are also reconciled rather than leaked). At most 20 per run (`max_destroys_per_scan`).
2. It writes `generated/children.yml`: one `destroy:<id>` job per target (`resource_group: tmp-runner-<id>`).
3. `expire:run` triggers that file as a child pipeline with `strategy: depend`: the parent fails if any destroy fails -> standard GitLab notification.
4. `destroy.sh`: re-checks (expired really expired, status active), sets `destroying`, `terraform destroy` against **that deployment's state only**
   (GitLab deletes the runner via the provider's destroy, i.e. *unregisters it*), removes orphaned job containers/volumes, verifies the state is empty, deletes the state,
   marks the record `destroyed` (environment stopped), writes audit events, notifies on failure.
5. `expire:housekeeping` deletes stopped records older than 90 days.

**Concurrency protection**: `resource_group` per deployment id (also for user-requested deletions) + GitLab state lock + the scan job's own resource group + the status
checks (`--expect`, "already destroyed" short-circuit). **Retry handling**: job `retry` (2x on script/system failures), `destroy_failed` records are retried every scan.
**Failed cleanup reconciliation**: the same scan; stuck `provisioning`/`destroying` and `failed` records are re-driven to `destroyed`.
**Permanent runner safety**: it is never in any state, record or Docker object created here; destroy only touches `gl-runner-<id>-*`
and the one `gitlab_user_runner` in that state; `cleanup-orphans.sh` selects by network/label of one deployment only (never prune).

### 9.3 Early deletion
Orchestrator workflow 2 (owner) / operator variant -> trigger `ACTION=destroy`. The same `destroy.sh` runs; for `DESTROY_REASON=user` it verifies `REQUESTER` equals the record's requester.

### Checkpoint 9 (accelerated test without waiting 30 days)
```bash
# as a Maintainer on a workstation with python3; the PAT needs the api scope
export CI_API_V4_URL=<GITLAB_URL>/api/v4 CI_PROJECT_ID=<PLATFORM_PROJECT_ID> REGISTRY_TOKEN=<MAINTAINER-PAT>
python3 scripts/glrunner.py registry-update tr-0a1b2c3d --set expires_at=2020-01-01T00:00:00Z
```
Then **Build > Pipeline schedules > Play** (or wait for the hour). Expected: `expire:scan` log line `target tr-0a1b2c3d (expired)`;
child pipeline `destroy:tr-0a1b2c3d` green; runner removed from GitLab and the host; state deleted; environment `stopped` with status `destroyed`;
audit package `tmp-runner-audit/tr-0a1b2c3d` contains `destroy_started` and `destroyed`.
Failure drill: stop the SSH access (e.g. remove the firewall rule), run a destroy -> record `destroy_failed`, notification sent; restore access -> next scan converts it to `destroyed`.
Concurrency drill: start two destroy pipelines for the same id at once -> the second waits (resource group) then reports "already destroyed".

---

## Phase 10 - Hardening, secrets, quotas, monitoring, acceptance

### 10.1 Hardening checklist
| Area | Action |
|---|---|
| Secrets | Only the variables of 2.5 exist; `TF_VAR_gitlab_token` masked+hidden+protected; rotate PAT, trigger token, read token at least every 90-180 days; separate Aria vault entries; never set `CI_DEBUG_TRACE` (workflow rule blocks it); Terraform log vars are unset by `common.sh` |
| State | Platform project membership = platform team only (state = runner tokens); no plan artifacts; state deleted at destroy; consider GitLab audit events streaming |
| Pipelines | Protected `main`, code-owner approval for `ci/`, `scripts/`, `.gitlab-ci.yml`, `allowed-scopes.json`; "Minimum role to use pipeline variables" set; instance/group runners disabled in the platform project |
| Docker host | dedicated host; SELinux enforcing; SSH key `from=`/`restrict`/forced command; `docker` group limited to `svc-tf-docker`; auditd rule on `/var/run/docker.sock`; patching window; no other workloads |
| Manager container | `no-new-privileges` (default), memory/CPU limits, log rotation; hardened profile (test in PoC first): `manager_cap_drop = ["ALL"]`, `manager_cap_add = ["CHOWN","DAC_OVERRIDE","FOWNER","SETGID","SETUID"]` |
| Job containers | `privileged=false` (hard-coded), `allowed_images` list of your registries, `job_cap_drop = ["NET_RAW","SYS_ADMIN","SYS_PTRACE","MKNOD"]` (adjust to your jobs), `job_security_opt = ["no-new-privileges:true"]` if no job needs sudo, per-job `memory/cpus`, `access_level = ref_protected` for sensitive projects, no socket in `volumes` |
| Image supply chain | internal registry mirror via `runner_image_repository`, pin tag *and* consider digest, scan images, keep runner minor = GitLab minor |
| Network | firewall flows of 0.3; egress filtering on the RHEL host to GitLab + registries (+ what jobs need); per-runner bridge networks (no inter-runner L2) |
| Provider limit | `pids_limit` cannot be set through the Docker provider (v4.7.0 has no such argument): enforce it with `default-ulimits nproc`/host cgroup limits (`TasksMax`) in `daemon.json`/systemd |

### 10.2 Quotas
* Platform-wide: `max_active_deployments` (20) enforced in `register:open` (and cheaply by Orchestrator before triggering if you add a check).
* Per runner: `job_concurrency` (2), `job_memory`, `job_cpus`, `manager_memory_mb`, `maximum_job_timeout` (1 h), lifetime <= 30 d.
* Host capacity rule of thumb: `max_active_deployments x job_concurrency x job_memory` must fit in host RAM with headroom (e.g. 20 x 2 x 2 GB = 80 GB).
* Per user/team quotas: add to `register:open` by counting records per `requester` (extend `registry_create`; one function).

### 10.3 Monitoring and alerts
* GitLab: alert on failed `expire:*` pipelines (project notification settings), on any record `destroy_failed`/`failed` (`ALERT_WEBHOOK_URL`) and on environments
  `active` with `expires_at` in the past longer than 2 h (`glrunner.py registry-list --status active`).
* Host: node-exporter + cAdvisor (CPU/RAM/disk, container count, `docker system df`), disk alert for `/var/lib/docker`.
* Runner: `listen_address = ":9252"` exposes Prometheus metrics inside the container; publish/scrape via a sidecar or the Docker network if you need per-runner metrics.
* Aria: Service Broker request failures, Orchestrator workflow run failures.
* Weekly report: `python3 scripts/glrunner.py registry-list` -> count, ages, owners.

### 10.4 End-to-end acceptance tests
See `RUNBOOK.md` section "Acceptance tests" (AT-01 ... AT-14).
