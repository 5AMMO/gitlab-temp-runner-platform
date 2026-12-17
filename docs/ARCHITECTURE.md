# Architecture

## 1. Components and responsibilities

| Component | Responsibility | Explicitly NOT responsible for |
|---|---|---|
| **Aria Automation Service Broker** | Catalogue items, request form, entitlements, request history shown to the user | Any runner logic |
| **Aria Orchestrator** | Fast-fail input validation, unique deployment id, trigger pipeline, wait for result, return non-secret outputs. Holds only the *trigger token* and a *read-only token* | Touching Docker, Terraform or runner tokens |
| **GitLab (platform project `runner-platform`)** | Source of truth for code, allow-list, pipeline definitions; **Terraform state per deployment**; **deployment registry** (Environments); audit packages; schedules | Running jobs (it only schedules them) |
| **Permanent GitLab Runner** (tag `tf-lifecycle`) | Executes *every* lifecycle job: validate, plan, apply, destroy, scan, housekeeping | Running user CI jobs for the platform project's consumers |
| **Terraform** | Creates/destroys: GitLab runner identity (`gitlab_user_runner`), Docker network, volume, image reference, runner manager container, expiry timestamps | Quota decisions, record keeping |
| **`scripts/glrunner.py`** (imperative glue) | Input validation, registry (Environment) updates, expiry scan, audit, runner-online check, state deletion | Creating infrastructure |
| **RHEL host + Docker CE** | Runs one *runner manager* container per deployment and the *job containers* those managers spawn | Anything else (dedicated host) |
| **Temporary runner** | Polls GitLab for jobs of ONE project/group with the requested tags | Never receives lifecycle jobs (reserved tags, scope restrictions) |

### Runner manager vs. job containers (important)
```
RHEL host  ──  dockerd  (one daemon, reached from the permanent runner via ssh://)
 ├─ gl-runner-tr-0a1b2c3d            ← MANAGER container (gitlab/gitlab-runner). Created by Terraform.
 │    mounts: /var/run/docker.sock (host)   volume gl-runner-tr-0a1b2c3d-config:/etc/gitlab-runner
 │    polls GitLab, never executes a job itself
 ├─ (job containers)                 ← SIBLING containers created at run time by the docker executor
 │    attached to network gl-runner-tr-0a1b2c3d-jobs, limited by memory/cpus/cap_drop in config.toml
 │    NOT managed by Terraform; removed by the executor after each job; orphans removed by
 │    scripts/cleanup-orphans.sh when the deployment is destroyed
 └─ gl-runner-tr-9f8e7d6c ...        ← another deployment: own network, own volume, own state
```
The manager only gets *job-container* power through the Docker socket. That socket is root-equivalent on
the daemon, so the host is dedicated and isolation between deployments is **network + quota level, not a
security boundary against a malicious job author** (see §5).

## 2. Architecture diagram

```mermaid
flowchart LR
  U[User] --> SB[Aria Service Broker<br/>catalogue item]
  SB --> VRO[Aria Orchestrator<br/>workflow]
  VRO -- "trigger token<br/>POST /trigger/pipeline" --> GL
  VRO -- "read_api token<br/>poll pipeline, read record" --> GL

  subgraph GL[GitLab - project runner-platform]
    PIPE[CI/CD pipelines]
    ST[(Terraform state<br/>one per deployment)]
    REG[(Registry = Environments<br/>tmp-runner/ID)]
    AUD[(Audit = generic packages)]
    SCH[Schedule hourly]
  end

  PIPE -- "jobs tagged tf-lifecycle" --> PR[Permanent runner<br/>terraform, python3, ssh, docker CLI]
  SCH --> PIPE
  PR -- "http backend + lock" --> ST
  PR -- "Environments API" --> REG
  PR -- "package upload" --> AUD
  PR -- "gitlab_user_runner<br/>PAT: create_runner, manage_runner" --> GLAPI[GitLab runners API]
  PR -- "ssh://svc-tf-docker<br/>docker system dial-stdio" --> RH

  subgraph RH[RHEL host - Docker CE]
    M1[manager gl-runner-ID1] --> J1[job containers]
    M2[manager gl-runner-ID2] --> J2[job containers]
  end
  M1 -- "poll jobs (glrt- token)" --> GL
  M2 -- "poll jobs" --> GL
```

## 3. Provisioning sequence

```mermaid
sequenceDiagram
  autonumber
  actor User
  participant SB as Service Broker
  participant VRO as Orchestrator
  participant GL as GitLab
  participant PR as Permanent runner
  participant TF as Terraform + glrunner.py
  participant RH as RHEL Docker host

  User->>SB: Request "Temporary GitLab Runner" (scope, label, tags)
  SB->>VRO: run workflow (inputs)
  VRO->>VRO: validate, generate tr-xxxxxxxx
  VRO->>GL: POST /trigger/pipeline ACTION=apply (token in form body)
  GL-->>VRO: 201 {id, web_url}
  GL->>PR: job register:open
  PR->>GL: validate again, quota check, create Environment tmp-runner/ID status=provisioning
  GL->>PR: job plan:terraform
  GL->>PR: job apply:terraform
  PR->>TF: terraform init (http backend, state tmp-runner-ID) and apply
  TF->>GL: POST /user/runners -> id + glrt- token (sensitive)
  TF->>RH: network, volume, image, container + upload config.toml (via ssh)
  RH->>GL: manager polls (runner online)
  TF->>TF: time_static + time_offset => expires_at (+30 d)
  PR->>GL: verify runner online, record status=active, expires_at, runner_id; audit event
  loop every pollSeconds
    VRO->>GL: GET /pipelines/:id (read token)
  end
  VRO->>GL: GET /environments?name=tmp-runner/ID (read token)
  VRO-->>SB: outputs: deploymentId, expiresAt, pipelineUrl
  SB-->>User: request completed
  Note over PR,GL: on any failure: rollback job destroys partial resources, record = failed/destroyed
```

## 4. Expiry and early-deletion sequence

```mermaid
sequenceDiagram
  autonumber
  participant SCH as Schedule (hourly, owner = service account)
  participant PR as Permanent runner
  participant GL as GitLab
  participant RH as RHEL host
  actor User
  participant VRO as Orchestrator

  SCH->>GL: start pipeline SCHEDULE_KIND=expiry
  GL->>PR: expire:scan
  PR->>GL: list Environments tmp-runner/* (available)
  PR->>PR: select status=active & expires_at<=now, stuck provisioning, failed, destroy_failed, stale destroying
  PR->>GL: artifact generated/children.yml (one job per deployment)
  GL->>PR: child pipeline: destroy:tr-xxxx (resource_group per deployment)
  PR->>GL: record status=destroying
  PR->>RH: terraform destroy (container, volume, network) ; retry after cleanup-orphans.sh
  PR->>GL: DELETE gitlab runner (inside terraform destroy), DELETE terraform state
  PR->>GL: record status=destroyed (environment stopped), audit event
  Note over PR,GL: any failure => status=destroy_failed, notification, retried by next hourly scan

  User->>VRO: "Delete Temporary GitLab Runner" (early deletion)
  VRO->>GL: trigger ACTION=destroy DESTROY_REASON=user
  GL->>PR: destroy:deployment (same destroy.sh, owner check)
```

## 5. Record lifecycle (deployment record = GitLab Environment `tmp-runner/<id>`)

```mermaid
stateDiagram-v2
  [*] --> provisioning: register:open
  provisioning --> active: apply OK + runner online
  provisioning --> failed: any job failed
  failed --> destroying: rollback / reconcile
  active --> destroying: expiry / user / admin
  provisioning --> destroying: stuck > 90 min (reconcile)
  destroying --> destroyed: terraform destroy + state deleted
  destroying --> destroy_failed: error
  destroy_failed --> destroying: next hourly scan / retry
  destroyed --> [*]: environment stopped; deleted after 90 days (housekeeping)
```

## 6. Trust boundaries and where each secret lives

| Secret | Created in | Stored | Who/what can read it | Never appears in |
|---|---|---|---|---|
| Provisioning PAT (`create_runner`, `manage_runner`) | service account | CI variable `TF_VAR_gitlab_token` (masked+hidden, protected) | jobs on protected refs on the permanent runner | logs, plan artifacts, outputs |
| Runner authentication token `glrt-…` | GitLab (returned once) | Terraform state (sensitive), `/etc/gitlab-runner/config.toml` (0600) in the volume | state readers (Maintainer+ of platform project), root on RHEL host | env vars, `docker inspect`, outputs, registry record, Orchestrator |
| Pipeline trigger token | platform project | Orchestrator SecureString attribute | Orchestrator admins | pipeline logs |
| Read-only project access token | platform project | Orchestrator SecureString attribute | Orchestrator admins | — (cannot read Terraform state: Reporter role) |
| SSH key to the RHEL host | permanent runner admin | CI file variable `RHEL_SSH_PRIVATE_KEY` (protected) | protected-ref jobs | logs (xtrace is never enabled) |
| `CI_JOB_TOKEN` | GitLab, per job | job environment | the job | logs |

Security consequences of the design (read before approving it):
1. **The Docker socket is a privilege boundary.** Anyone who can run jobs on a temporary runner can usually
   escape to root on the RHEL host (job containers may be started with arbitrary images; privileged mode is off by
   default and the config denies it, but the manager itself holds the socket). Only grant runners to scopes you trust at least as much as you trust the host owner,
   keep the host dedicated, and prefer `access_level = ref_protected` for sensitive projects.
2. **Terraform state contains the runner token.** State access = runner takeover. GitLab restricts state write/lock/delete to
   Maintainer+ and read to Developer+, so keep the platform project membership small.
3. **Pipeline variables sent by Orchestrator are visible** in the pipeline UI to project members. They contain no secrets.
