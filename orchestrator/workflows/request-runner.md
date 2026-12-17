# Workflow 1 - "Request Temporary GitLab Runner"

Folder: `Company/GitLab Temp Runner`  (Design > Workflows). Uses the actions of module
`com.company.gitlabrunner` (see `../actions/`). ES5 JavaScript only.

## Inputs (what the requester sees in Service Broker)

| Name | Type | Notes |
|---|---|---|
| `scope` | string | value source = action `gitlabListAllowedScopes` (drop-down), e.g. `project:11111 \| example-group/example-project` |
| `runnerLabel` | string | 3-40 chars, `[A-Za-z0-9 ._-]`; shown in the GitLab runner description |
| `tags` | string | comma separated, lowercase; default `docker` |
| `accessLevel` | string | `not_protected` (default) or `ref_protected` (runner only runs jobs on protected branches/tags) |

## Attributes (workflow variables - not editable by the requester)

| Name | Type | Initial value |
|---|---|---|
| `deploymentId` | string | |
| `requester` | string | |
| `requestId` | string | |
| `scopeType`, `scopeId`, `labelClean`, `tagsNormalized`, `accessLevelClean` | string | |
| `pipelineId`, `pipelineUrl`, `pipelineStatus` | string | |
| `pipelineFinished`, `pipelineSuccess` | boolean | false |
| `pollCount` | number | 0 |
| `maxPolls`, `pollSeconds` | number | computed |
| `expiresAt`, `runnerDescription` | string | |

## Outputs (visible in the request details - never a token)

| Name | Type |
|---|---|
| `deploymentId` | string |
| `status` | string (`active`) |
| `runnerDescription` | string |
| `expiresAt` | string (RFC3339) |
| `pipelineUrl` | string |

## Schema (draw this in the workflow editor)

```
[Start] -> (1) Validate and initialise -> (2) Trigger pipeline -> (3) Poll pipeline -> <Decision: finished?>
              |                                                       ^                 | yes
              | any exception                                         |  no and         v
              v                                                       |  pollCount<max  (5) Fetch record -> [End]
          [End: failed]                                               +-----------------+
                                                       no and pollCount>=max -> (4) Timeout -> [End: failed]
```

Decision element custom expression: `pipelineFinished == true`  (true -> task 5, false -> decision
`pollCount >= maxPolls` (true -> task 4, false -> task 3)).

## Scriptable task 1 - Validate and initialise
IN: `scope, runnerLabel, tags, accessLevel`   OUT: all attributes listed above.

```javascript
var m = System.getModule("com.company.gitlabrunner");

// 1. fast-fail validation (the pipeline validates again, authoritatively)
var v = m.validateRunnerRequest(scope, runnerLabel, tags, accessLevel);
scopeType        = v.get("scopeType");
scopeId          = v.get("scopeId");
labelClean       = v.get("label");
tagsNormalized   = v.get("tags");
accessLevelClean = v.get("accessLevel");

// 2. unique identity of this deployment
deploymentId = m.newDeploymentId();

// 3. who asked? (best effort - see docs/ORCHESTRATOR.md "Requester identity")
var ctx = System.getContext();
var user = null;
if (ctx != null) { user = ctx.getParameter("__metadata_userName"); }
requester = String(user || "unknown").replace(/[^A-Za-z0-9._@\-]/g, "_").substring(0, 64);

var runId = (ctx != null) ? (ctx.getParameter("__metadata_workflowRunId") || "") : "";
requestId = String(runId || deploymentId).replace(/[^A-Za-z0-9._\-]/g, "_").substring(0, 64);

// 4. polling parameters from the configuration element
var cfg = m.getPlatformConfig();
pollSeconds = parseInt(cfg.get("pollSeconds"), 10);
maxPolls = Math.ceil((parseInt(cfg.get("timeoutMinutes"), 10) * 60) / pollSeconds);
pollCount = 0;

System.log("Deployment " + deploymentId + " requested by " + requester + " for " + scopeType + ":" + scopeId);
```

## Scriptable task 2 - Trigger pipeline
IN: `deploymentId, scopeType, scopeId, tagsNormalized, labelClean, accessLevelClean, requester, requestId`
OUT: `pipelineId, pipelineUrl`

```javascript
var m = System.getModule("com.company.gitlabrunner");
var vars = new Properties();
vars.put("ACTION", "apply");
vars.put("DEPLOYMENT_ID", deploymentId);
vars.put("SCOPE_TYPE", scopeType);
vars.put("SCOPE_ID", scopeId);
vars.put("RUNNER_TAGS", tagsNormalized);
vars.put("RUNNER_LABEL", labelClean);
vars.put("ACCESS_LEVEL", accessLevelClean);
vars.put("REQUESTER", requester);
vars.put("REQUEST_ID", requestId);

var r = m.gitlabTriggerPipeline(vars);
pipelineId  = r.get("pipelineId");
pipelineUrl = r.get("webUrl");
System.log("Pipeline started: " + pipelineUrl);   // the URL contains no secret
```

## Scriptable task 3 - Poll pipeline
IN: `pipelineId, pollSeconds, pollCount`   OUT: `pollCount, pipelineStatus, pipelineFinished, pipelineSuccess`

```javascript
System.sleep(pollSeconds * 1000);
pollCount = pollCount + 1;
var p = System.getModule("com.company.gitlabrunner").gitlabGetPipeline(pipelineId);
pipelineStatus   = p.get("status");
pipelineFinished = p.get("finished");
pipelineSuccess  = p.get("success");
System.log("Pipeline " + pipelineId + ": " + pipelineStatus + " (poll " + pollCount + "/" + maxPolls + ")");
```

## Scriptable task 4 - Timeout
IN: `deploymentId, pipelineUrl`

```javascript
// The pipeline keeps running. If it succeeds later the runner simply exists (and expires normally);
// if it hangs, the hourly reconcile job removes records stuck in 'provisioning'.
throw "Timed out waiting for provisioning of " + deploymentId + ". It may still complete - check " +
      pipelineUrl + ". Do not re-submit; contact the platform team with this deployment id.";
```

## Scriptable task 5 - Fetch record, produce outputs
IN: `deploymentId, pipelineSuccess, pipelineStatus, pipelineUrl, labelClean`
OUT: `expiresAt, runnerDescription` and workflow outputs `deploymentId, status, runnerDescription, expiresAt, pipelineUrl`

```javascript
var rec = System.getModule("com.company.gitlabrunner").gitlabGetDeployment(deploymentId);
var recStatus = (rec != null) ? rec.get("status") : "missing";

if (!pipelineSuccess || recStatus != "active") {
    throw "Provisioning failed for " + deploymentId + " (pipeline " + pipelineStatus + ", record " + recStatus +
          "). Automatic rollback is performed by the pipeline. Details: " + pipelineUrl;
}
expiresAt = rec.get("expires_at");
runnerDescription = "tmp-runner " + deploymentId + " | " + labelClean;
System.log("Runner " + rec.get("runner_id") + " active until " + expiresAt);
```

Output bindings (workflow Outputs tab): `status` = constant string `active` set in this task via an extra
attribute, or add `var status = "active";` with `status` as OUT. `pipelineUrl`, `deploymentId`,
`expiresAt`, `runnerDescription` come from the attributes above.

## Failure handling summary
| Where it fails | What happens |
|---|---|
| Input validation (task 1) | Workflow fails instantly with a readable message; nothing created in GitLab |
| Trigger rejected (HTTP 4xx, e.g. 401 token, 400 workflow rules) | Workflow fails with the HTTP status; nothing created |
| Pipeline fails | The pipeline's own `rollback:terraform` job destroys partial resources and marks the record `failed`/`destroyed`; workflow reports failure with the pipeline URL |
| Orchestrator restarts / timeout | Pipeline continues independently; record stays `provisioning` until success or the hourly reconcile removes it after 90 minutes |
