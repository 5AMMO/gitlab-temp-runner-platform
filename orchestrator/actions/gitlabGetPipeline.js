/**
 * Action:  gitlabGetPipeline
 * Module:  com.company.gitlabrunner
 * Inputs:  pipelineId (string)
 * Returns: Properties { status: string, webUrl: string, finished: boolean, success: boolean }
 *
 * GET /api/v4/projects/:id/pipelines/:pipeline_id  with the read-only project access token.
 * Status values documented by GitLab: created, waiting_for_resource, preparing, waiting_for_callback,
 * pending, running, success, failed, canceling, canceled, skipped, manual, scheduled.
 */
if (!/^[0-9]{1,12}$/.test(String(pipelineId))) {
    throw "Illegal pipeline id";
}
var cfg = System.getModule("com.company.gitlabrunner").getPlatformConfig();
var response = System.getModule("com.company.gitlabrunner").gitlabApiCall(
    "GET",
    "/api/v4/projects/" + cfg.get("platformProjectId") + "/pipelines/" + pipelineId,
    "",
    true
);
if (response.get("statusCode") != 200) {
    throw "Cannot read pipeline " + pipelineId + " (HTTP " + response.get("statusCode") + ")";
}
var body = JSON.parse(response.get("body"));
var terminal = ["success", "failed", "canceled", "skipped"];
var finished = false;
for (var i = 0; i < terminal.length; i++) {
    if (body.status == terminal[i]) { finished = true; }
}
var result = new Properties();
result.put("status", body.status);
result.put("webUrl", body.web_url);
result.put("finished", finished);
result.put("success", body.status == "success");
return result;
