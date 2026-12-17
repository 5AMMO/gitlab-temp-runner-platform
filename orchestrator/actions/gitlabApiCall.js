/**
 * Action:  gitlabApiCall
 * Module:  com.company.gitlabrunner
 * Inputs:  method       (string)  GET | POST | PUT | DELETE
 *          path         (string)  e.g. /api/v4/projects/123/pipelines/456   (must start with /api/v4/)
 *          formBody     (string)  application/x-www-form-urlencoded body, or "" for none
 *          useReadToken (boolean) true -> send header PRIVATE-TOKEN with the read-only project token
 * Returns: Properties { statusCode: number, body: string }
 *
 * The single place where HTTP happens. Requirements: the "HTTP-REST" plug-in and a REST host that
 * points at the GitLab base URL (Library > HTTP-REST > Configuration > Add a REST host), with
 * authentication = None (tokens are added per request) and GitLab's CA imported in
 * Control Center > Certificates.
 *
 * SECURITY: the request body of the trigger call contains the trigger token. Nothing in this action
 * logs the body, the headers or the URL query. Error messages contain only method, path and status.
 */
if (path.indexOf("/api/v4/") != 0) {
    throw "gitlabApiCall: path must start with /api/v4/";
}
var cfg = System.getModule("com.company.gitlabrunner").getPlatformConfig();

var host = null;
var hosts = Server.findAllForType("REST:RESTHost");
for (var i = 0; i < hosts.length; i++) {
    if (hosts[i].name == cfg.get("restHostName")) {
        host = hosts[i];
        break;
    }
}
if (host == null) {
    throw "REST host '" + cfg.get("restHostName") + "' not found (run 'Add a REST host' first)";
}

var attempts = 0;
var maxAttempts = 4;
while (true) {
    attempts++;
    var request = host.createRequest(method, path, formBody ? formBody : "");
    request.setHeader("Accept", "application/json");
    if (formBody) {
        request.contentType = "application/x-www-form-urlencoded";
    }
    if (useReadToken) {
        request.setHeader("PRIVATE-TOKEN", cfg.get("readToken"));
    }
    var response = request.execute();
    var status = response.statusCode;
    if ((status == 429 || status >= 500) && attempts < maxAttempts) {
        System.sleep(attempts * 3000);
        continue;
    }
    var result = new Properties();
    result.put("statusCode", status);
    result.put("body", response.contentAsString);
    return result;
}
