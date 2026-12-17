/**
 * Action:  gitlabTriggerPipeline
 * Module:  com.company.gitlabrunner
 * Inputs:  variables (Properties)  pipeline variables, e.g. { ACTION: "apply", DEPLOYMENT_ID: "tr-..." }
 * Returns: Properties { pipelineId: string, webUrl: string, status: string }
 *
 * POST /api/v4/projects/:id/trigger/pipeline   (documented GitLab "trigger a pipeline with a token")
 * form fields: token, ref, variables[KEY]=value
 *
 * The trigger token only starts pipelines for this one project; the pipeline itself validates every
 * variable again. Never put secrets into `variables`: trigger variables are visible in the pipeline UI.
 */
var cfg = System.getModule("com.company.gitlabrunner").getPlatformConfig();

var pairs = [];
pairs.push("token=" + encodeURIComponent(cfg.get("triggerToken")));
pairs.push("ref=" + encodeURIComponent(cfg.get("ref")));
var keys = variables.keys;
for (var i = 0; i < keys.length; i++) {
    var key = keys[i];
    if (!/^[A-Z][A-Z0-9_]{0,39}$/.test(key)) {
        throw "Illegal pipeline variable name";
    }
    pairs.push(encodeURIComponent("variables[" + key + "]") + "=" + encodeURIComponent(String(variables.get(key))));
}

var response = System.getModule("com.company.gitlabrunner").gitlabApiCall(
    "POST",
    "/api/v4/projects/" + cfg.get("platformProjectId") + "/trigger/pipeline",
    pairs.join("&"),
    false
);
var status = response.get("statusCode");
if (status != 201 && status != 200) {
    // GitLab error bodies do not echo the token; still keep the message short.
    throw "GitLab refused the pipeline trigger (HTTP " + status + "): " +
          String(response.get("body")).substring(0, 300);
}
var body = JSON.parse(response.get("body"));
var result = new Properties();
result.put("pipelineId", String(body.id));
result.put("webUrl", body.web_url);
result.put("status", body.status);
return result;
