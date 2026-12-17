#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""glrunner.py - helper CLI of the temporary GitLab Runner platform.

Runs ONLY on the permanent runner, inside lifecycle pipeline jobs. Standard library only,
Python >= 3.6 (RHEL 8 ships 3.6, RHEL 9 ships 3.9).

Responsibilities (everything that is NOT infrastructure and therefore not Terraform):
  * validate and normalise pipeline inputs (never trust trigger variables)
  * keep the non-secret DEPLOYMENT RECORD in a GitLab Environment (name tmp-runner/<id>,
    JSON in the description field)
  * scan the registry for expired / stuck deployments and emit a child pipeline
  * write audit events (job artifact + GitLab generic package registry)
  * delete a finished Terraform state, wait for the new runner to come online

Secrets handling: this tool never prints tokens. It reads
  REGISTRY_TOKEN   (optional PRIVATE-TOKEN used instead of the job token)
  CI_JOB_TOKEN     (default credential, header JOB-TOKEN)
  TF_VAR_gitlab_token (only for verify-runner, header PRIVATE-TOKEN)
"""
from __future__ import print_function

import argparse
import base64
import datetime
import json
import os
import re
import shlex
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

DEPLOYMENT_ID_RE = re.compile(r"^tr-[a-f0-9]{8}$")
REQUESTER_RE = re.compile(r"^[A-Za-z0-9._@\-]{1,64}$")
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._\-]{1,38}[A-Za-z0-9]$")
SCOPE_TYPES = ("project", "group")
ACCESS_LEVELS = ("not_protected", "ref_protected")
DESTROY_REASONS = ("user", "expired", "reconcile", "admin", "rollback")

STATUS_ACTIVE = "active"
STATUS_PROVISIONING = "provisioning"
STATUS_FAILED = "failed"
STATUS_DESTROYING = "destroying"
STATUS_DESTROYED = "destroyed"
STATUS_DESTROY_FAILED = "destroy_failed"
ALL_STATUSES = (STATUS_PROVISIONING, STATUS_ACTIVE, STATUS_FAILED, STATUS_DESTROYING,
                STATUS_DESTROYED, STATUS_DESTROY_FAILED)

EXIT_VALIDATION = 2
EXIT_CONFLICT = 3


class PlatformError(Exception):
    pass


class ValidationError(PlatformError):
    pass


class ConflictError(PlatformError):
    pass


# --------------------------------------------------------------------------- helpers
def load_json(path):
    with open(path, "r") as handle:
        return json.load(handle)


def platform_cfg():
    return load_json(os.path.join(ROOT, "config", "platform.json"))


def allowed_scopes():
    return load_json(os.path.join(ROOT, "config", "allowed-scopes.json")).get("scopes", [])


def utcnow():
    fake = os.environ.get("GLR_FAKE_NOW")
    if fake:
        return parse_time(fake)
    return datetime.datetime.utcnow().replace(microsecond=0)


def fmt_time(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


_TIME_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$")


def parse_time(value):
    """Parse RFC3339/ISO8601 into a naive UTC datetime (Python 3.6 compatible)."""
    match = _TIME_RE.match(str(value).strip())
    if not match:
        raise ValueError("unparseable timestamp: %r" % (value,))
    year, month, day, hour, minute, second = [int(match.group(i)) for i in range(1, 7)]
    dt = datetime.datetime(year, month, day, hour, minute, second)
    tz = match.group(8)
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        digits = tz[1:].replace(":", "")
        offset = datetime.timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
        dt = dt - sign * offset
    return dt


def compact_json(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True)


def log(message):
    print("[glrunner] %s" % message, file=sys.stderr)


# --------------------------------------------------------------------------- validation
def _truthy(value):
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def normalise_tags(raw, cfg, run_untagged):
    tags = []
    for item in str(raw or "").split(","):
        item = item.strip().lower()
        if item and item not in tags:
            tags.append(item)
    if len(tags) > cfg["max_tags"]:
        raise ValidationError("too many tags (max %d)" % cfg["max_tags"])
    regex = re.compile(cfg["tag_regex"])
    for tag in tags:
        if not regex.match(tag):
            raise ValidationError("invalid tag %r (must match %s)" % (tag, cfg["tag_regex"]))
        for prefix in cfg["reserved_tag_prefixes"]:
            if tag.startswith(prefix):
                raise ValidationError("tag %r uses reserved prefix %r" % (tag, prefix))
    if not tags and not run_untagged:
        raise ValidationError("at least one tag is required unless RUN_UNTAGGED=true")
    return tags


def validate_deployment_id(value):
    if not DEPLOYMENT_ID_RE.match(value or ""):
        raise ValidationError("DEPLOYMENT_ID must match %s" % DEPLOYMENT_ID_RE.pattern)
    return value


def validate_apply(env, cfg, scopes):
    """Return the normalised, validated request. Pure function (unit tested)."""
    dep = validate_deployment_id(env.get("DEPLOYMENT_ID", ""))

    scope_type = env.get("SCOPE_TYPE", "")
    if scope_type not in SCOPE_TYPES:
        raise ValidationError("SCOPE_TYPE must be one of %s" % (SCOPE_TYPES,))
    scope_raw = env.get("SCOPE_ID", "")
    if not re.match(r"^[0-9]{1,12}$", scope_raw):
        raise ValidationError("SCOPE_ID must be a positive integer")
    scope_id = int(scope_raw)
    scope = None
    for entry in scopes:
        if entry.get("type") == scope_type and int(entry.get("id", -1)) == scope_id:
            scope = entry
            break
    if scope is None:
        raise ValidationError("%s %d is not in config/allowed-scopes.json" % (scope_type, scope_id))

    platform_project = env.get("CI_PROJECT_ID", "")
    if scope_type == "project" and platform_project and str(scope_id) == platform_project:
        raise ValidationError("the platform project itself can never be a runner scope")

    run_untagged = _truthy(env.get("RUN_UNTAGGED", "false"))
    tags = normalise_tags(env.get("RUNNER_TAGS", ""), cfg, run_untagged)

    access_level = env.get("ACCESS_LEVEL", "not_protected") or "not_protected"
    if access_level not in ACCESS_LEVELS:
        raise ValidationError("ACCESS_LEVEL must be one of %s" % (ACCESS_LEVELS,))

    requester = env.get("REQUESTER", "")
    if not REQUESTER_RE.match(requester):
        raise ValidationError("REQUESTER must match %s" % REQUESTER_RE.pattern)

    request_id = env.get("REQUEST_ID", "") or "n/a"
    if not REQUEST_ID_RE.match(request_id):
        raise ValidationError("REQUEST_ID must match %s" % REQUEST_ID_RE.pattern)

    label = env.get("RUNNER_LABEL", "") or "temporary runner"
    if not LABEL_RE.match(label):
        raise ValidationError("RUNNER_LABEL must be 3-40 chars of [A-Za-z0-9 ._-]")

    days_raw = env.get("LIFETIME_DAYS", "") or str(cfg["lifetime_days_default"])
    if not re.match(r"^[0-9]{1,3}$", days_raw):
        raise ValidationError("LIFETIME_DAYS must be an integer")
    days = int(days_raw)
    if days < 1 or days > cfg["lifetime_days_max"]:
        raise ValidationError("LIFETIME_DAYS must be between 1 and %d" % cfg["lifetime_days_max"])

    return {
        "deployment_id": dep,
        "scope_type": scope_type,
        "scope_id": scope_id,
        "scope_path": scope.get("path", ""),
        "tags": tags,
        "run_untagged": run_untagged,
        "access_level": access_level,
        "requester": requester,
        "request_id": request_id,
        "runner_label": label,
        "lifetime_days": days,
    }


def validate_destroy(env):
    dep = validate_deployment_id(env.get("DEPLOYMENT_ID", ""))
    reason = env.get("DESTROY_REASON", "") or "user"
    if reason not in DESTROY_REASONS:
        raise ValidationError("DESTROY_REASON must be one of %s" % (DESTROY_REASONS,))
    requester = env.get("REQUESTER", "") or "system"
    if not REQUESTER_RE.match(requester):
        raise ValidationError("REQUESTER must match %s" % REQUESTER_RE.pattern)
    return {"deployment_id": dep, "reason": reason, "requester": requester}


def tf_env_from_request(values):
    return {
        "TF_STATE_NAME": "tmp-runner-%s" % values["deployment_id"],
        "TF_VAR_deployment_id": values["deployment_id"],
        "TF_VAR_scope_type": values["scope_type"],
        "TF_VAR_scope_id": str(values["scope_id"]),
        "TF_VAR_runner_tags": json.dumps(values["tags"]),
        "TF_VAR_run_untagged": "true" if values["run_untagged"] else "false",
        "TF_VAR_access_level": values["access_level"],
        "TF_VAR_requester": values["requester"],
        "TF_VAR_request_id": values["request_id"],
        "TF_VAR_runner_label": values["runner_label"],
        "TF_VAR_lifetime_days": str(values["lifetime_days"]),
    }


def emit_exports(mapping):
    for key in sorted(mapping):
        print("export %s=%s" % (key, shlex.quote(str(mapping[key]))))


# --------------------------------------------------------------------------- GitLab API
class GitLabApi(object):
    def __init__(self, base=None, project_id=None, token=None, token_kind=None):
        self.base = (base or os.environ.get("CI_API_V4_URL", "")).rstrip("/")
        self.project_id = project_id or os.environ.get("CI_PROJECT_ID", "")
        if not self.base:
            raise PlatformError("CI_API_V4_URL is not set")
        if token:
            self.auth_header = {token_kind or "PRIVATE-TOKEN": token}
        elif os.environ.get("REGISTRY_TOKEN"):
            self.auth_header = {"PRIVATE-TOKEN": os.environ["REGISTRY_TOKEN"]}
        elif os.environ.get("CI_JOB_TOKEN"):
            self.auth_header = {"JOB-TOKEN": os.environ["CI_JOB_TOKEN"]}
        else:
            raise PlatformError("no REGISTRY_TOKEN or CI_JOB_TOKEN available")
        cafile = os.environ.get("CI_SERVER_TLS_CA_FILE") or None
        self.ctx = ssl.create_default_context(cafile=cafile)

    def request(self, method, path, params=None, form=None, data=None, basic_job_token=False,
                ok=(200, 201, 202, 204), retries=3):
        """Return (status, parsed_body, headers). Retries 429 / 5xx / network errors."""
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        body = None
        headers = {"Accept": "application/json"}
        if basic_job_token and os.environ.get("CI_JOB_TOKEN") and not os.environ.get("REGISTRY_TOKEN"):
            raw = ("gitlab-ci-token:%s" % os.environ["CI_JOB_TOKEN"]).encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        else:
            headers.update(self.auth_header)
        if form is not None:
            body = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif data is not None:
            body = data
            headers["Content-Type"] = "application/octet-stream"
        last = None
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                resp = urllib.request.urlopen(req, timeout=60, context=self.ctx)
                status, payload, hdrs = resp.getcode(), resp.read(), resp.headers
            except urllib.error.HTTPError as err:
                status, payload, hdrs = err.code, err.read(), err.headers
            except (urllib.error.URLError, OSError) as err:
                last = "network error: %s" % err
                time.sleep(2 * (attempt + 1))
                continue
            if status in (429, 500, 502, 503, 504) and attempt < retries:
                last = "HTTP %d" % status
                time.sleep(2 * (attempt + 1))
                continue
            parsed = None
            if payload:
                try:
                    parsed = json.loads(payload.decode("utf-8"))
                except ValueError:
                    parsed = payload.decode("utf-8", "replace")[:500]
            if status not in ok:
                # Never echo request headers/body: they may contain tokens.
                raise PlatformError("%s %s -> HTTP %d: %s" % (method, path, status, str(parsed)[:300]))
            return status, parsed, hdrs
        raise PlatformError("%s %s failed after retries (%s)" % (method, path, last))

    def project_path(self, suffix):
        return "/projects/%s%s" % (urllib.parse.quote(str(self.project_id), safe=""), suffix)


# --------------------------------------------------------------------------- registry (Environments)
def env_name(cfg, dep):
    return cfg["environment_prefix"] + dep


def parse_record(environment):
    try:
        rec = json.loads(environment.get("description") or "{}")
    except ValueError:
        rec = {}
    return rec if isinstance(rec, dict) else {}


def list_records(api, cfg, states=None):
    """Return [(environment, record)] for every tmp-runner/* environment."""
    result = []
    prefix = cfg["environment_prefix"]
    page = 1
    while True:
        params = {"search": prefix.rstrip("/"), "per_page": 100, "page": page}
        if states:
            params["states"] = states
        _, body, _ = api.request("GET", api.project_path("/environments"), params=params)
        body = body or []
        for environment in body:
            if str(environment.get("name", "")).startswith(prefix):
                result.append((environment, parse_record(environment)))
        if len(body) < 100:
            break
        page += 1
    return result


def find_env(api, cfg, dep):
    _, body, _ = api.request("GET", api.project_path("/environments"),
                             params={"name": env_name(cfg, dep)})
    if body:
        return body[0]
    return None


def registry_create(api, cfg, values, pipeline_id, pipeline_url):
    existing = find_env(api, cfg, values["deployment_id"])
    if existing is not None:
        raise ConflictError("deployment %s already exists in the registry (state=%s)"
                            % (values["deployment_id"], existing.get("state")))
    active = [r for e, r in list_records(api, cfg, states="available")]
    if len(active) >= cfg["max_active_deployments"]:
        raise ConflictError("quota reached: %d active deployments (max %d)"
                            % (len(active), cfg["max_active_deployments"]))
    record = {
        "v": 1,
        "deployment_id": values["deployment_id"],
        "status": STATUS_PROVISIONING,
        "requester": values["requester"],
        "request_id": values["request_id"],
        "label": values["runner_label"],
        "scope_type": values["scope_type"],
        "scope_id": values["scope_id"],
        "scope_path": values["scope_path"],
        "tags": values["tags"],
        "run_untagged": values["run_untagged"],
        "access_level": values["access_level"],
        "lifetime_days": values["lifetime_days"],
        "requested_at": fmt_time(utcnow()),
        "pipeline_id": str(pipeline_id or ""),
    }
    form = {"name": env_name(cfg, values["deployment_id"]), "description": compact_json(record)}
    if pipeline_url:
        form["external_url"] = pipeline_url
    api.request("POST", api.project_path("/environments"), form=form)
    return record


def registry_update(api, cfg, dep, changes, expect=None):
    environment = find_env(api, cfg, dep)
    if environment is None:
        raise PlatformError("deployment %s not found in registry" % dep)
    record = parse_record(environment)
    if expect and record.get("status") not in expect:
        raise ConflictError("deployment %s has status %r, expected one of %s"
                            % (dep, record.get("status"), sorted(expect)))
    record.update(changes)
    record["updated_at"] = fmt_time(utcnow())
    api.request("PUT", api.project_path("/environments/%s" % environment["id"]),
                form={"description": compact_json(record)})
    if record.get("status") == STATUS_DESTROYED and environment.get("state") != "stopped":
        # stop WITHOUT running any on_stop action: the destroy already happened in Terraform.
        api.request("POST", api.project_path("/environments/%s/stop" % environment["id"]),
                    form={"force": "true"})
    return record


def registry_get(api, cfg, dep):
    environment = find_env(api, cfg, dep)
    if environment is None:
        return None, None
    return environment, parse_record(environment)


# --------------------------------------------------------------------------- expiry logic
def scan_targets(entries, cfg, now):
    """entries: [(environment, record)] -> [(deployment_id, reason)] (pure, unit tested)."""
    targets = []
    prov_limit = datetime.timedelta(minutes=cfg["provisioning_timeout_minutes"])
    destroy_limit = datetime.timedelta(minutes=cfg["destroying_timeout_minutes"])
    for environment, rec in entries:
        dep = rec.get("deployment_id") or str(environment.get("name", "")).split("/", 1)[-1]
        if not DEPLOYMENT_ID_RE.match(dep or ""):
            continue
        status = rec.get("status")
        reason = None
        try:
            if status == STATUS_ACTIVE:
                if rec.get("expires_at") and parse_time(rec["expires_at"]) <= now:
                    reason = "expired"
            elif status == STATUS_PROVISIONING:
                started = parse_time(rec.get("requested_at") or environment.get("created_at"))
                if now - started > prov_limit:
                    reason = "reconcile"
            elif status in (STATUS_FAILED, STATUS_DESTROY_FAILED):
                reason = "reconcile"
            elif status == STATUS_DESTROYING:
                since = parse_time(rec.get("updated_at") or environment.get("updated_at"))
                if now - since > destroy_limit:
                    reason = "reconcile"
        except ValueError:
            reason = "reconcile"  # unreadable timestamps: clean up rather than leak a runner
        if reason:
            targets.append((dep, reason))
    return targets


CHILD_HEADER = """# GENERATED by scripts/glrunner.py scan-expired - do not edit.
include:
  - local: ci/common.yml
  - local: ci/destroy.yml

workflow:
  rules:
    - when: always

"""


def render_children(targets):
    out = [CHILD_HEADER]
    if not targets:
        out.append("noop:\n  extends: .lifecycle-job\n  stage: destroy\n"
                   "  script:\n    - echo \"nothing expired - no work\"\n")
        return "".join(out)
    for dep, reason in targets:
        if not DEPLOYMENT_ID_RE.match(dep) or reason not in DESTROY_REASONS:
            raise PlatformError("refusing to render unsafe target %r/%r" % (dep, reason))
        out.append(
            "destroy:{dep}:\n"
            "  extends: .destroy-job\n"
            "  resource_group: tmp-runner-{dep}\n"
            "  variables:\n"
            "    ACTION: destroy\n"
            "    DEPLOYMENT_ID: {dep}\n"
            "    DESTROY_REASON: {reason}\n"
            "    REQUESTER: system\n\n".format(dep=dep, reason=reason))
    return "".join(out)


# --------------------------------------------------------------------------- audit
def write_audit(dep, event, detail, record=None, upload=True):
    now = utcnow()
    entry = {
        "ts": fmt_time(now),
        "event": event,
        "deployment_id": dep,
        "actor": os.environ.get("GITLAB_USER_LOGIN", "unknown"),
        "pipeline_url": os.environ.get("CI_PIPELINE_URL", ""),
        "job_url": os.environ.get("CI_JOB_URL", ""),
        "detail": detail or "",
        "record": record or {},
    }
    name = "%s-%s.json" % (now.strftime("%Y%m%dT%H%M%SZ"), event)
    directory = os.path.join(os.environ.get("CI_PROJECT_DIR", ROOT), "audit")
    if not os.path.isdir(directory):
        os.makedirs(directory)
    path = os.path.join(directory, "%s-%s" % (dep, name))
    with open(path, "w") as handle:
        json.dump(entry, handle, indent=2, sort_keys=True)
    log("audit %s written to %s" % (event, path))
    if upload and os.environ.get("AUDIT_UPLOAD", "true") != "false":
        try:
            api = GitLabApi()
            api.request("PUT", api.project_path("/packages/generic/tmp-runner-audit/%s/%s"
                                                % (dep, name)),
                        params={"select": "package_file"},
                        data=json.dumps(entry, sort_keys=True).encode())
        except PlatformError as err:
            log("WARNING audit upload failed: %s" % err)
            if os.environ.get("AUDIT_STRICT") == "true":
                raise
    return path


# --------------------------------------------------------------------------- commands
def cmd_env(args):
    cfg = platform_cfg()
    action = os.environ.get("ACTION", "")
    if action == "apply":
        values = validate_apply(os.environ, cfg, allowed_scopes())
        emit_exports(tf_env_from_request(values))
    elif action == "destroy":
        values = validate_destroy(os.environ)
        dep = values["deployment_id"]
        mapping = {"TF_STATE_NAME": "tmp-runner-%s" % dep, "TF_VAR_deployment_id": dep}
        record = None
        if not args.no_registry:
            _, record = registry_get(GitLabApi(), cfg, dep)
        if record:
            # restore the original (validated at creation time) inputs so that Terraform's
            # configuration evaluation matches the state.
            mapping.update({
                "TF_VAR_scope_type": record.get("scope_type", "project"),
                "TF_VAR_scope_id": str(record.get("scope_id", 1)),
                "TF_VAR_runner_tags": json.dumps(record.get("tags", [])),
                "TF_VAR_run_untagged": "true" if record.get("run_untagged") else "false",
                "TF_VAR_access_level": record.get("access_level", "not_protected"),
                "TF_VAR_requester": record.get("requester", "unknown"),
                "TF_VAR_request_id": record.get("request_id", "n/a"),
                "TF_VAR_runner_label": record.get("label", "temporary runner"),
                "TF_VAR_lifetime_days": str(record.get("lifetime_days", 30)),
            })
        else:
            if not args.no_registry:
                log("WARNING: no registry record for %s - using placeholder inputs" % dep)
            mapping.update({"TF_VAR_scope_type": "project", "TF_VAR_scope_id": "1",
                            "TF_VAR_runner_tags": "[]", "TF_VAR_run_untagged": "false"})
        mapping["GLR_DESTROY_REASON"] = values["reason"]
        mapping["GLR_DESTROY_REQUESTER"] = values["requester"]
        emit_exports(mapping)
    else:
        raise ValidationError("ACTION must be 'apply' or 'destroy'")
    return 0


def cmd_registry_create(args):
    cfg = platform_cfg()
    values = validate_apply(os.environ, cfg, allowed_scopes())
    api = GitLabApi()
    registry_create(api, cfg, values, os.environ.get("CI_PIPELINE_ID"),
                    os.environ.get("CI_PIPELINE_URL"))
    log("record %s created (status=provisioning)" % values["deployment_id"])
    return 0


def cmd_registry_update(args):
    cfg = platform_cfg()
    validate_deployment_id(args.deployment_id)
    changes = {}
    if args.status:
        if args.status not in ALL_STATUSES:
            raise ValidationError("unknown status %r" % args.status)
        changes["status"] = args.status
    for item in args.set or []:
        key, _, value = item.partition("=")
        if not re.match(r"^[a-z_]{1,32}$", key):
            raise ValidationError("bad key %r" % key)
        changes[key] = value[:500]
    if args.tf_output:
        outputs = load_json(args.tf_output)
        for key in ("runner_id", "provisioned_at", "expires_at", "container_name"):
            if key in outputs:
                changes[key] = outputs[key]["value"]
    expect = set(args.expect.split(",")) if args.expect else None
    record = registry_update(GitLabApi(), cfg, args.deployment_id, changes, expect)
    log("record %s -> status=%s" % (args.deployment_id, record.get("status")))
    return 0


def cmd_registry_get(args):
    cfg = platform_cfg()
    validate_deployment_id(args.deployment_id)
    environment, record = registry_get(GitLabApi(), cfg, args.deployment_id)
    if environment is None:
        print("{}")
        return 1
    record["environment_state"] = environment.get("state")
    print(json.dumps(record, indent=2, sort_keys=True))
    return 0


def cmd_registry_list(args):
    cfg = platform_cfg()
    wanted = set(args.status.split(",")) if args.status else None
    rows = []
    for environment, record in list_records(GitLabApi(), cfg, states=args.states):
        if wanted and record.get("status") not in wanted:
            continue
        rows.append(record)
    print(json.dumps(rows, indent=2, sort_keys=True))
    return 0


def cmd_scan_expired(args):
    cfg = platform_cfg()
    entries = list_records(GitLabApi(), cfg, states="available")
    now = utcnow()
    targets = scan_targets(entries, cfg, now)
    limit = cfg["max_destroys_per_scan"]
    if len(targets) > limit:
        log("%d targets found, limiting this run to %d" % (len(targets), limit))
        targets = targets[:limit]
    out_dir = os.path.dirname(args.out)
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    with open(args.out, "w") as handle:
        handle.write(render_children(targets))
    soon = 0
    for _, record in entries:
        try:
            if record.get("status") == STATUS_ACTIVE and \
                    parse_time(record["expires_at"]) - now < datetime.timedelta(hours=24):
                soon += 1
        except (KeyError, ValueError):
            pass
    log("registry: %d available deployment(s); %d to destroy now; %d expire within 24h"
        % (len(entries), len(targets), soon))
    for dep, reason in targets:
        log("  target %s (%s)" % (dep, reason))
    return 0


def cmd_housekeeping(args):
    cfg = platform_cfg()
    api = GitLabApi()
    cutoff = utcnow() - datetime.timedelta(days=cfg["registry_retention_days"])
    removed = 0
    for environment, record in list_records(api, cfg, states="stopped"):
        try:
            updated = parse_time(record.get("updated_at") or environment.get("updated_at"))
        except ValueError:
            continue
        if updated < cutoff:
            api.request("DELETE", api.project_path("/environments/%s" % environment["id"]))
            removed += 1
    log("housekeeping removed %d stopped record(s) older than %d days"
        % (removed, cfg["registry_retention_days"]))
    return 0


def cmd_audit(args):
    validate_deployment_id(args.deployment_id)
    cfg = platform_cfg()
    record = None
    if not args.no_record:
        try:
            _, record = registry_get(GitLabApi(), cfg, args.deployment_id)
        except PlatformError as err:
            log("WARNING: could not read record for audit: %s" % err)
    write_audit(args.deployment_id, args.event, args.detail, record)
    return 0


def cmd_delete_state(args):
    validate_deployment_id(args.deployment_id)
    api = GitLabApi()
    status, _, _ = api.request(
        "DELETE", api.project_path("/terraform/state/tmp-runner-%s" % args.deployment_id),
        basic_job_token=True, ok=(200, 204, 404))
    log("terraform state tmp-runner-%s deleted (HTTP %d)" % (args.deployment_id, status))
    return 0


def cmd_verify_runner(args):
    """Wait until the new runner reports online. Uses the provisioning PAT (manage_runner)."""
    token = os.environ.get("TF_VAR_gitlab_token")
    base = os.environ.get("CI_SERVER_URL", "").rstrip("/")
    if not token or not base:
        raise PlatformError("TF_VAR_gitlab_token / CI_SERVER_URL missing")
    api = GitLabApi(base=base + "/api/v4", project_id="0", token=token)
    deadline = time.time() + args.timeout
    status_text = "unknown"
    while time.time() < deadline:
        _, body, _ = api.request("GET", "/runners/%d" % args.runner_id)
        status_text = str((body or {}).get("status"))
        if (body or {}).get("online"):
            log("runner %d is online (status=%s)" % (args.runner_id, status_text))
            return 0
        time.sleep(5)
    raise PlatformError("runner %d did not come online within %ds (last status=%s)"
                        % (args.runner_id, args.timeout, status_text))


def cmd_notify(args):
    url = os.environ.get("ALERT_WEBHOOK_URL")
    if not url:
        log("ALERT_WEBHOOK_URL not set - notification skipped")
        return 0
    payload = json.dumps({"text": "[tmp-runner] %s" % args.message,
                          "pipeline": os.environ.get("CI_PIPELINE_URL", "")}).encode()
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        urllib.request.urlopen(req, timeout=15)
    except (urllib.error.URLError, OSError) as err:
        log("WARNING webhook failed: %s" % err)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command")
    sub.required = True

    p = sub.add_parser("env", help="validate pipeline variables and print shell exports")
    p.add_argument("--no-registry", action="store_true")
    p.set_defaults(func=cmd_env)

    p = sub.add_parser("registry-create")
    p.set_defaults(func=cmd_registry_create)

    p = sub.add_parser("registry-update")
    p.add_argument("deployment_id")
    p.add_argument("--status")
    p.add_argument("--expect", help="comma separated statuses the record must currently have")
    p.add_argument("--set", action="append", help="key=value (repeatable)")
    p.add_argument("--tf-output", help="path to `terraform output -json`")
    p.set_defaults(func=cmd_registry_update)

    p = sub.add_parser("registry-get")
    p.add_argument("deployment_id")
    p.set_defaults(func=cmd_registry_get)

    p = sub.add_parser("registry-list")
    p.add_argument("--status")
    p.add_argument("--states", help="environment states filter: available|stopped|stopping")
    p.set_defaults(func=cmd_registry_list)

    p = sub.add_parser("scan-expired")
    p.add_argument("--out", default="generated/children.yml")
    p.set_defaults(func=cmd_scan_expired)

    p = sub.add_parser("housekeeping")
    p.set_defaults(func=cmd_housekeeping)

    p = sub.add_parser("audit")
    p.add_argument("deployment_id")
    p.add_argument("event")
    p.add_argument("--detail", default="")
    p.add_argument("--no-record", action="store_true")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("delete-state")
    p.add_argument("deployment_id")
    p.set_defaults(func=cmd_delete_state)

    p = sub.add_parser("verify-runner")
    p.add_argument("--runner-id", type=int, required=True)
    p.add_argument("--timeout", type=int, default=180)
    p.set_defaults(func=cmd_verify_runner)

    p = sub.add_parser("notify")
    p.add_argument("message")
    p.set_defaults(func=cmd_notify)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ValidationError as err:
        print("VALIDATION ERROR: %s" % err, file=sys.stderr)
        return EXIT_VALIDATION
    except ConflictError as err:
        print("CONFLICT: %s" % err, file=sys.stderr)
        return EXIT_CONFLICT
    except PlatformError as err:
        print("ERROR: %s" % err, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
