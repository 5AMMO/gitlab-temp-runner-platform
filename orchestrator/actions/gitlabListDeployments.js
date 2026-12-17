/**
 * Action:  gitlabListDeployments
 * Module:  com.company.gitlabrunner
 * Inputs:  includeAll (boolean)  true = every deployment (operators), false = only the caller's
 * Returns: Array/string   "tr-0a1b2c3d | team a builds | expires 2027-01-16"
 *
 * Used as the value source of the drop-down in the "Delete temporary GitLab Runner" form.
 * The deployment id is always the first 11 characters of each entry.
 *
 * Caller identity: Orchestrator exposes the requesting user in the workflow context. When this action
 * is evaluated by a Service Broker form the context may not be available - in that case the list is
 * NOT filtered and the ownership check in the workflow and in the pipeline (reason=user) is what
 * protects other people's deployments. Verify __metadata_userName in your 8.18 build (docs/ORCHESTRATOR.md).
 */
var user = null;
try {
    var ctx = System.getContext();
    if (ctx != null) { user = ctx.getParameter("__metadata_userName"); }
} catch (e) {
    user = null;
}

var cfg = System.getModule("com.company.gitlabrunner").getPlatformConfig();
var response = System.getModule("com.company.gitlabrunner").gitlabApiCall(
    "GET",
    "/api/v4/projects/" + cfg.get("platformProjectId") + "/environments?search=tmp-runner&states=available&per_page=100",
    "",
    true
);
if (response.get("statusCode") != 200) {
    throw "Cannot list deployments (HTTP " + response.get("statusCode") + ")";
}
var envs = JSON.parse(response.get("body"));
var rows = [];
for (var i = 0; i < envs.length; i++) {
    if (String(envs[i].name).indexOf("tmp-runner/") != 0) { continue; }
    var rec = {};
    try { rec = JSON.parse(envs[i].description || "{}"); } catch (e2) { continue; }
    if (rec.status != "active" && rec.status != "failed" && rec.status != "destroy_failed") { continue; }
    if (!includeAll && user != null && rec.requester != user) { continue; }
    var expires = rec.expires_at ? String(rec.expires_at).substring(0, 10) : "n/a";
    rows.push(rec.deployment_id + " | " + rec.label + " | expires " + expires);
}
rows.sort();
return rows;
