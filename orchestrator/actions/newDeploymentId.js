/**
 * Action:  newDeploymentId
 * Module:  com.company.gitlabrunner
 * Inputs:  (none)
 * Returns: string   tr-<8 lowercase hex>
 *
 * The id is the unique identity of the whole deployment: GitLab environment tmp-runner/<id>,
 * Terraform state tmp-runner-<id>, Docker names gl-runner-<id>-*. The pipeline refuses an id that
 * already exists, so a (very unlikely) collision fails safely instead of overwriting anything.
 */
var raw = System.nextUUID().replace(/-/g, "").toLowerCase();
return "tr-" + raw.substring(0, 8);
