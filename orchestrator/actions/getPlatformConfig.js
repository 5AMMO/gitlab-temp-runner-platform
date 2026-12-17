/**
 * Action:  getPlatformConfig
 * Module:  com.company.gitlabrunner          (Design > Actions > New module)
 * Inputs:  (none)
 * Returns: Properties
 *
 * Reads the Configuration Element  Company/GitLabTempRunner / Platform  (Design > Configurations).
 * Expected attributes:
 *   restHostName      string        name of the REST host created in Phase 7 (e.g. gitlab-platform)
 *   platformProjectId string        numeric id of the runner-platform GitLab project
 *   ref               string        branch that holds the pipeline definition (protected), e.g. main
 *   triggerToken      SecureString  pipeline trigger token (Settings > CI/CD > Pipeline trigger tokens)
 *   readToken         SecureString  project access token, role Reporter, scope read_api
 *   pollSeconds       number        pipeline polling interval, e.g. 20
 *   timeoutMinutes    number        give up waiting after this many minutes, e.g. 25
 *   allowedScopesPath string        config/allowed-scopes.json
 *
 * ES5 only (Orchestrator uses Rhino). Secrets are returned inside the Properties object: never
 * pass that object to System.log().
 */
var category = Server.getConfigurationElementCategoryWithPath("Company/GitLabTempRunner");
if (category == null) {
    throw "Configuration category 'Company/GitLabTempRunner' does not exist";
}

var element = null;
var elements = category.configurationElements;
for (var i = 0; i < elements.length; i++) {
    if (elements[i].name == "Platform") {
        element = elements[i];
        break;
    }
}
if (element == null) {
    throw "Configuration element 'Platform' not found in Company/GitLabTempRunner";
}

var keys = ["restHostName", "platformProjectId", "ref", "triggerToken", "readToken",
            "pollSeconds", "timeoutMinutes", "allowedScopesPath"];
var props = new Properties();
for (var k = 0; k < keys.length; k++) {
    var attribute = element.getAttributeWithKey(keys[k]);
    if (attribute == null || attribute.value == null || attribute.value === "") {
        throw "Configuration attribute '" + keys[k] + "' is missing or empty";
    }
    props.put(keys[k], attribute.value);
}
return props;
