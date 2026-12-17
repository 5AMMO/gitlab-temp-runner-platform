/**
 * Action:  validateRunnerRequest
 * Module:  com.company.gitlabrunner
 * Inputs:  scope       (string)  "project:11111 | group/project"  as produced by gitlabListAllowedScopes
 *          label       (string)  3-40 chars [A-Za-z0-9 ._-]
 *          tags        (string)  comma separated
 *          accessLevel (string)  not_protected | ref_protected
 * Returns: Properties { scopeType, scopeId, label, tags, accessLevel }   or throws a readable message
 *
 * FAST-FAIL ONLY. The authoritative validation (allow-list from the repository, reserved tag prefixes,
 * quota, duplicate ids) is repeated by scripts/glrunner.py in the pipeline. This action gives the
 * requester an immediate, friendly error in Service Broker instead of a failed pipeline later.
 * Keep the regexes in sync with config/platform.json.
 */
var m = /^(project|group):([0-9]{1,12})(\s*\|.*)?$/.exec(String(scope));
if (m == null) {
    throw "Invalid scope selection";
}
var cleanLabel = String(label).replace(/^\s+|\s+$/g, "");
if (!/^[A-Za-z0-9][A-Za-z0-9 ._\-]{1,38}[A-Za-z0-9]$/.test(cleanLabel)) {
    throw "Label must be 3-40 characters: letters, digits, space, dot, underscore, hyphen";
}
if (accessLevel != "not_protected" && accessLevel != "ref_protected") {
    throw "Invalid access level";
}

var reserved = ["tf-lifecycle", "lifecycle", "permanent", "platform"];
var seen = {};
var tagList = [];
var parts = String(tags).split(",");
for (var i = 0; i < parts.length; i++) {
    var t = parts[i].replace(/^\s+|\s+$/g, "").toLowerCase();
    if (t === "" || seen[t]) { continue; }
    if (!/^[a-z0-9][a-z0-9._\-]{0,30}$/.test(t)) {
        throw "Invalid tag '" + t + "' (lowercase letters, digits, . _ - ; max 31 chars)";
    }
    for (var r = 0; r < reserved.length; r++) {
        if (t.indexOf(reserved[r]) == 0) {
            throw "Tag '" + t + "' uses a reserved prefix";
        }
    }
    seen[t] = true;
    tagList.push(t);
}
if (tagList.length == 0) {
    throw "At least one tag is required";
}
if (tagList.length > 8) {
    throw "At most 8 tags are allowed";
}

var result = new Properties();
result.put("scopeType", m[1]);
result.put("scopeId", m[2]);
result.put("label", cleanLabel);
result.put("tags", tagList.join(","));
result.put("accessLevel", accessLevel);
return result;
