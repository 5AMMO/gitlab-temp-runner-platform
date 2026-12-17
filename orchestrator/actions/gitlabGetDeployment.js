/**
 * Action:  gitlabGetDeployment
 * Module:  com.company.gitlabrunner
 * Inputs:  deploymentId (string)  tr-xxxxxxxx
 * Returns: Properties  (the non-secret deployment record) or null when the deployment does not exist
 *
 * The record is JSON stored in the description of the GitLab environment  tmp-runner/<id>
 * (GET /api/v4/projects/:id/environments?name=...). It never contains a runner token.
 */
if (!/^tr-[a-f0-9]{8}$/.test(String(deploymentId))) {
    throw "Illegal deployment id";
}
var cfg = System.getModule("com.company.gitlabrunner").getPlatformConfig();
var response = System.getModule("com.company.gitlabrunner").gitlabApiCall(
    "GET",
    "/api/v4/projects/" + cfg.get("platformProjectId") + "/environments?name=" +
        encodeURIComponent("tmp-runner/" + deploymentId),
    "",
    true
);
if (response.get("statusCode") != 200) {
    throw "Cannot read deployment record (HTTP " + response.get("statusCode") + ")";
}
var list = JSON.parse(response.get("body"));
if (list.length == 0) {
    return null;
}
var record = {};
try {
    record = JSON.parse(list[0].description || "{}");
} catch (e) {
    record = {};
}
var result = new Properties();
for (var key in record) {
    if (record.hasOwnProperty(key)) {
        result.put(key, typeof record[key] == "object" ? JSON.stringify(record[key]) : String(record[key]));
    }
}
result.put("environmentState", list[0].state);
return result;
