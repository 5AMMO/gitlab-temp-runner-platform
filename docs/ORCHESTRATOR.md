# Aria Orchestrator and Service Broker integration (phases 7 and 8)

> **Verification status.** I could not retrieve the Aria Automation 8.18 pages for Orchestrator scripting and Service Broker content sources in
> full (search returned fragments and older 8.12-8.17 pages). Menu names below follow Aria Automation 8.x conventions; every UI path and every
> scripting call that is not certain is marked **[verify]** with a concrete test. The GitLab side (endpoints, variables) is verified against the GitLab docs.

## 1. How the pieces talk

```
Service Broker --(workflow inputs)--> Orchestrator workflow --HTTPS--> GitLab
  trigger:  POST  /api/v4/projects/<id>/trigger/pipeline         (form body: token, ref, variables[...])   - trigger token
  poll:     GET   /api/v4/projects/<id>/pipelines/<pipeline_id>                                            - read token (header PRIVATE-TOKEN)
  record:   GET   /api/v4/projects/<id>/environments?name=tmp-runner/<deployment_id>                       - read token
  scopes:   GET   /api/v4/projects/<id>/repository/files/config%2Fallowed-scopes.json/raw?ref=main         - read token
```
Orchestrator never talks to Docker/Terraform, never receives or stores a runner token. Its two GitLab tokens can only (a) start pipelines of one project and (b) read
(Reporter + `read_api`) that project.

## 2. Orchestrator prerequisites

1. **Trust the GitLab certificate.** Orchestrator Control Center (`https://<VRO_FQDN>/vco-controlcenter`) > **Certificates** > **Import** (from URL
   `<GITLAB_URL>`, or upload the internal CA). Restart the Orchestrator service if prompted. Without this, REST calls fail with PKIX/certificate errors.
2. **HTTP-REST plug-in** present (it ships with Orchestrator; Control Center > Plug-ins). **[verify]** under Design > Workflows > Library > HTTP-REST.
3. Embedded Orchestrator connected in Automation Assembler (Infrastructure > Connections > Integrations) - normally pre-configured; confirm the integration shows as the default Orchestrator.

## 3. Create the REST host
Design > Workflows > Library > **HTTP-REST > Configuration > Add a REST host** > Run:

| Field | Value |
|---|---|
| Name | `gitlab-platform` (must equal `restHostName` in the configuration element) |
| URL | `<GITLAB_URL>` (no trailing path, no `/api/v4`) |
| Connection / operation timeout | 30 / 60 seconds |
| Host authentication | **None** (the actions add the `PRIVATE-TOKEN` header or the form token themselves) |
| Certificate | accept, or already trusted per step 2 |

Expected: the host appears under **Inventory > HTTP-REST > REST hosts**. The actions find it with `Server.findAllForType("REST:RESTHost")` **[verify]**; if your
build exposes the type under another id, use the **Inventory** view to read the type and adjust the one line in `gitlabApiCall.js`.

## 4. Configuration element holding the settings and secrets
Design > **Configurations** > New folder `Company` > folder `GitLabTempRunner` > **New element** `Platform`. Attributes:

| Attribute | Type | Value |
|---|---|---|
| `restHostName` | string | `gitlab-platform` |
| `platformProjectId` | string | numeric id of `runner-platform` |
| `ref` | string | `main` |
| `triggerToken` | **SecureString** | pipeline trigger token (Phase 2.2) |
| `readToken` | **SecureString** | project access token `orchestrator-read` |
| `pollSeconds` | number | `20` |
| `timeoutMinutes` | number | `25` |
| `allowedScopesPath` | string | `config/allowed-scopes.json` |

Restrict who can edit the element: Administration > Access control (or the element's *Permissions*): only Orchestrator admins. Do not bind these attributes as workflow
inputs/outputs; actions read them at run time so they never appear in a workflow token's input/output list.

## 5. Actions (Design > Actions > New module `com.company.gitlabrunner`)
Create one action per file in `orchestrator/actions/`, paste the file body (without the leading comment block if you prefer), and set the signature:

| Action | Inputs (name:type) | Return type |
|---|---|---|
| `getPlatformConfig` | - | `Properties` |
| `gitlabApiCall` | `method:string`, `path:string`, `formBody:string`, `useReadToken:boolean` | `Properties` |
| `newDeploymentId` | - | `string` |
| `validateRunnerRequest` | `scope:string`, `label:string`, `tags:string`, `accessLevel:string` | `Properties` |
| `gitlabTriggerPipeline` | `variables:Properties` | `Properties` |
| `gitlabGetPipeline` | `pipelineId:string` | `Properties` |
| `gitlabGetDeployment` | `deploymentId:string` | `Properties` |
| `gitlabListDeployments` | `includeAll:boolean` | `Array/string` |
| `gitlabListAllowedScopes` | - | `Array/string` |

All scripts are ES5 (Orchestrator's Rhino engine): no `let`, `const`, arrow functions or template strings.

### Checkpoint 7a - test each action in isolation (Run the action from its editor, or wrap in a test workflow)
* `getPlatformConfig` -> a Properties object with 8 keys. Failure message names the missing attribute.
* `gitlabListAllowedScopes` -> `["group:22222 | example-group/team-a","project:11111 | example-group/example-project"]` (your real scopes).
* `newDeploymentId` -> e.g. `tr-5f3a9c1e`.
* `gitlabGetPipeline` with an existing pipeline id -> `status=success`, `finished=true`.
* `gitlabGetDeployment("tr-0a1b2c3d")` after Phase 6 -> Properties including `status`, `expires_at`, `runner_id`. For an unknown id -> `null`.
* Negative: `validateRunnerRequest("project:1","x","tf-lifecycle","not_protected")` throws.
Check the **log** of each run: it must not contain any token or the trigger body.

## 6. Workflows
Build them exactly as specified in
* `orchestrator/workflows/request-runner.md` - "Request Temporary GitLab Runner" (inputs, attributes, outputs, 5 scriptable tasks, decision/loop/timeout).
* `orchestrator/workflows/delete-runner.md` - "Delete Temporary GitLab Runner" and its operator clone.

Editor steps (Design > Workflows > New): General (name, folder `Company/GitLab Temp Runner`, version 1.0.0) > Inputs > Attributes > Outputs; Schema: drag **Scriptable task**
elements, rename them, bind IN/OUT variables on each task's *IN*/*OUT* tabs (every variable the script reads must be an IN, every one it writes an OUT), add a **Decision**
element with the custom expressions from the markdown, and connect the *exception* path of every task to the End element. On the **Presentation** tab give each input a
display name and description; set the `scope` value-options to *Action* `gitlabListAllowedScopes`.
Validate the workflow (the **Validate** button) and run it from the client.

### Requester identity **[verify]**
Both workflows read `System.getContext().getParameter("__metadata_userName")`. In Automation 8.x workflow runs started from Service Broker carry request metadata
(user name, organisation, ...) in the workflow context. Confirm in your 8.18.1 tenant: run a throwaway workflow with `System.log(System.getContext().getParameterNames())` ... if the
key is missing, the requester becomes `unknown` and **ownership checks fail closed for non-operators** (the pipeline rejects `reason=user` for a mismatching requester),
so fix this before publishing. Alternative if needed: add a hidden form field filled by Service Broker's custom form "Requested by" binding.

### Checkpoint 7b
Run workflow 1 from the Orchestrator client:
inputs `scope = project:<ALLOWED_PROJECT_ID> | ...`, `runnerLabel = it test`, `tags = docker,it`, `accessLevel = not_protected`.
Expected: the log shows `Pipeline started: https://.../pipelines/<id>`, `Pipeline <id>: running (poll n/..)` lines, then `Runner <id> active until 2027-...`; outputs
`deploymentId`, `status=active`, `expiresAt`, `pipelineUrl`; the runner is online in GitLab. Failure drill: run with tag `tf-lifecycle` -> the workflow fails in task 1 before GitLab is called; run with a scope
that was removed from the allow-list -> the pipeline's `register:open` fails and the workflow reports `failed` with the pipeline URL. Then run workflow 2 for the same deployment -> record `destroyed`.

## 7. API examples (what actually goes over the wire)

**Trigger** (token in the form body, never in the URL; the workflow also never logs it):
```http
POST /api/v4/projects/4242/trigger/pipeline HTTP/1.1
Host: gitlab.example.com
Content-Type: application/x-www-form-urlencoded

token=<TRIGGER-TOKEN>&ref=main&variables%5BACTION%5D=apply&variables%5BDEPLOYMENT_ID%5D=tr-0a1b2c3d&variables%5BSCOPE_TYPE%5D=project&variables%5BSCOPE_ID%5D=11111&variables%5BRUNNER_TAGS%5D=docker%2Cbuild&variables%5BRUNNER_LABEL%5D=team%20a%20builds&variables%5BACCESS_LEVEL%5D=not_protected&variables%5BREQUESTER%5D=jane.doe&variables%5BREQUEST_ID%5D=run-8f2c
```
Response `201 Created` (fields documented by GitLab; illustrative values):
```json
{ "id": 90312, "iid": 218, "project_id": 4242, "ref": "main", "status": "created", "source": "trigger",
  "web_url": "https://gitlab.example.com/platform/runner-platform/-/pipelines/90312" }
```
Errors: `400` = workflow rules rejected the pipeline (e.g. ref not protected, debug trace set); `401/404` = bad/expired trigger token or wrong project id.

**Poll:**
```http
GET /api/v4/projects/4242/pipelines/90312
PRIVATE-TOKEN: <READ-TOKEN>
```
```json
{ "id": 90312, "status": "running", "ref": "main", "source": "trigger", "web_url": "https://gitlab.example.com/platform/runner-platform/-/pipelines/90312" }
```
Terminal statuses used: `success`, `failed`, `canceled`, `skipped`. Anything else keeps the loop going until `timeoutMinutes`.

**Read the record:**
```http
GET /api/v4/projects/4242/environments?name=tmp-runner%2Ftr-0a1b2c3d
PRIVATE-TOKEN: <READ-TOKEN>
```
```json
[ { "id": 17, "name": "tmp-runner/tr-0a1b2c3d", "state": "available",
    "description": "{\"deployment_id\":\"tr-0a1b2c3d\",\"status\":\"active\",\"requester\":\"jane.doe\",\"label\":\"team a builds\",\"scope_type\":\"project\",\"scope_id\":11111,\"tags\":[\"docker\",\"build\"],\"runner_id\":4711,\"provisioned_at\":\"2026-12-17T10:22:41Z\",\"expires_at\":\"2027-01-16T10:22:41Z\"}" } ]
```
There is no token anywhere in this record.

## 8. Publish through Service Broker (Phase 8)  **[verify names in 8.18.1]**

1. **Content source.** Service Broker > **Content & Policies > Content Sources > New** > type **VMware Aria Automation Orchestrator workflows** (shown as "Orchestrator" source;
   a *source project* is requested - choose the Automation project that owns the requests, e.g. `Platform-Runners`) > select the workflow folder `Company/GitLab Temp Runner` > **Create & Import**.
   Expected: both/all three workflows listed as imported items under **Content**.
2. **Customise the form.** Content > the item > **Customize form**:

| Field | Control | Value source | Constraints |
|---|---|---|---|
| Target project/group (`scope`) | Drop-down | External source: action `com.company.gitlabrunner/gitlabListAllowedScopes` | required |
| Runner label (`runnerLabel`) | Text | - | required, 3-40 chars, pattern `^[A-Za-z0-9][A-Za-z0-9 ._-]{1,38}[A-Za-z0-9]$` |
| Tags (`tags`) | Text | default `docker` | required, help text: lowercase, comma-separated, max 8; reserved prefixes forbidden |
| Access level (`accessLevel`) | Radio/drop-down | constants `not_protected`, `ref_protected` | default `not_protected` |
| Delete item: Deployment (`deployment`) | Drop-down | External source: action `gitlabListDeployments(includeAll=false)` (operator item: `true`) | required |
Add a form description: "Temporary runner. Automatically deleted 30 days after provisioning."
3. **Release/version.** On each workflow version change, import again and **release** the new version in the content source.
4. **Entitlements = Content Sharing policy.** **Content & Policies > Policies > Content Sharing > New policy**: scope = project `Platform-Runners` (or organisation), content = items
   *Request Temporary GitLab Runner* and *Delete Temporary GitLab Runner*, audience = the user group(s) that may request runners. Second policy: *Delete ... (operator)* only for the platform-operators group.
   (In 8.x "entitlements" were replaced by content-sharing policies.)
5. **Request tracking.** Users follow progress in Service Broker under **Consume** (the request/history view of the item; workflow runs are listed with status, inputs and **outputs**:
   `deploymentId`, `expiresAt`, `pipelineUrl`). Operators can open the same run in Orchestrator (**Workflow runs**) for logs. The authoritative
   *deployment record* is GitLab > **Operate > Environments > tmp-runner/<id>** (and the Terraform state/audit packages).

### Checkpoint 8
1. As a normal user (member of the entitled group and of the project): Catalogue shows *Request Temporary GitLab Runner* but not the operator item.
2. Submit with a valid scope: request status moves to *Completed*; outputs visible; runner online; `register:open` log shows the requester name.
3. Submit invalid tags (`tf-lifecycle`): request fails immediately with the validation message.
4. Submit *Delete* for your own deployment: completes; the drop-down shows only your active deployments (if requester filtering works in forms - otherwise it lists all and the ownership check rejects others).
5. As a user not in the group: the item is invisible and a direct API call is refused.

## 9. Limitations specific to Service Broker + Orchestrator
* A workflow content item is not an Automation *deployment*: it has no native lease, no Day-2 actions, no deployment object in **Consume > Deployments** **[verify]**. This is why the
  deployment record, expiry and deletion live in GitLab, and why "Delete" is a second catalogue item instead of a Day-2 action.
  If you require a real deployment object with lease and a Day-2 "Delete", the supported pattern is an Automation **custom resource** (type backed by these two workflows for create/delete)
  consumed from a cloud template with a 30-day lease policy. It reuses all code here; the GitLab scheduled expiry then becomes a safety net. It is more Aria configuration and was not chosen as the baseline because you specified catalogue item + workflow.
* The workflow waits for the pipeline in a loop with `System.sleep`: an Orchestrator service restart during provisioning loses the *wait*, not the provisioning (the pipeline and record carry on).
* Orchestrator cannot give the requester a runner token (and should not): the runner is registered to the chosen project/group, which is the access mechanism.
