# Workflow 2 - "Delete Temporary GitLab Runner" (early deletion)

Build **two** catalogue items from the same logic. They differ only in the attribute `operatorMode`
(an *attribute*, so a requester cannot override it through the API):

| Workflow | `operatorMode` | Entitled to | Pipeline `DESTROY_REASON` |
|---|---|---|---|
| Delete Temporary GitLab Runner | `false` | all requesters | `user` (pipeline verifies requester = record owner) |
| Delete Temporary GitLab Runner (operator) | `true` | platform operators only | `admin` |

## Inputs
| Name | Type | Notes |
|---|---|---|
| `deployment` | string | value source = action `gitlabListDeployments` (`includeAll` = `operatorMode`); the first 11 characters are the deployment id |

## Attributes
`operatorMode` (boolean), `deploymentId`, `requester`, `reason`, `pipelineId`, `pipelineUrl`, `pipelineStatus`,
`pipelineFinished`, `pipelineSuccess`, `pollCount`, `maxPolls`, `pollSeconds`.

## Outputs
`deploymentId` (string), `status` (string: `destroyed`), `pipelineUrl` (string).

## Schema
```
[Start] -> (1) Validate and authorise -> (2) Trigger destroy -> (3) Poll pipeline -> <finished?> -> (4) Confirm -> [End]
                                                                   ^_____ loop (same decision/timeout as workflow 1) ____|
```

## Scriptable task 1 - Validate and authorise
```javascript
var m = System.getModule("com.company.gitlabrunner");
deploymentId = String(deployment).substring(0, 11);
if (!/^tr-[a-f0-9]{8}$/.test(deploymentId)) { throw "Invalid deployment selection"; }

var ctx = System.getContext();
var user = (ctx != null) ? ctx.getParameter("__metadata_userName") : null;
requester = String(user || "unknown").replace(/[^A-Za-z0-9._@\-]/g, "_").substring(0, 64);

var rec = m.gitlabGetDeployment(deploymentId);
if (rec == null) { throw "Deployment " + deploymentId + " does not exist"; }
if (rec.get("status") == "destroyed" || rec.get("status") == "destroying") {
    throw "Deployment " + deploymentId + " is already " + rec.get("status");
}
if (!operatorMode && rec.get("requester") != requester) {
    throw "Only the requester (" + rec.get("requester") + ") or a platform operator may delete " + deploymentId;
}
reason = operatorMode ? "admin" : "user";

var cfg = m.getPlatformConfig();
pollSeconds = parseInt(cfg.get("pollSeconds"), 10);
maxPolls = Math.ceil((parseInt(cfg.get("timeoutMinutes"), 10) * 60) / pollSeconds);
pollCount = 0;
```

## Scriptable task 2 - Trigger destroy
```javascript
var vars = new Properties();
vars.put("ACTION", "destroy");
vars.put("DEPLOYMENT_ID", deploymentId);
vars.put("REQUESTER", requester);
vars.put("DESTROY_REASON", reason);
var r = System.getModule("com.company.gitlabrunner").gitlabTriggerPipeline(vars);
pipelineId = r.get("pipelineId");
pipelineUrl = r.get("webUrl");
```

## Scriptable task 3 - Poll pipeline
Identical to workflow 1, task 3 (with the same `Decision` and timeout task).

## Scriptable task 4 - Confirm
```javascript
if (!pipelineSuccess) {
    throw "Deletion of " + deploymentId + " failed (pipeline " + pipelineStatus + "). The hourly reconcile job " +
          "retries failed deletions automatically. Details: " + pipelineUrl;
}
var rec = System.getModule("com.company.gitlabrunner").gitlabGetDeployment(deploymentId);
var status = (rec != null) ? rec.get("status") : "destroyed";
if (status != "destroyed") { throw "Pipeline finished but record is '" + status + "': " + pipelineUrl; }
```
