/**
 * Action:  gitlabListAllowedScopes
 * Module:  com.company.gitlabrunner
 * Inputs:  (none)
 * Returns: Array/string   "project:11111 | example-group/example-project"
 *
 * Reads config/allowed-scopes.json from the platform repository (GET .../repository/files/:path/raw)
 * so there is ONE source of truth, reviewed through merge requests. The read-only token needs
 * role Reporter + scope read_api.
 */
var cfg = System.getModule("com.company.gitlabrunner").getPlatformConfig();
var response = System.getModule("com.company.gitlabrunner").gitlabApiCall(
    "GET",
    "/api/v4/projects/" + cfg.get("platformProjectId") + "/repository/files/" +
        encodeURIComponent(cfg.get("allowedScopesPath")) + "/raw?ref=" + encodeURIComponent(cfg.get("ref")),
    "",
    true
);
if (response.get("statusCode") != 200) {
    throw "Cannot read allowed scopes (HTTP " + response.get("statusCode") + ")";
}
var doc = JSON.parse(response.get("body"));
var rows = [];
for (var i = 0; i < doc.scopes.length; i++) {
    var s = doc.scopes[i];
    rows.push(s.type + ":" + s.id + " | " + s.path);
}
rows.sort();
return rows;
