"""Hand off an approved R2 release to the website's protected PR workflow."""

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory


WEBSITE = "glh5835/UTSC"
PIN_PATH = "web/deployment/production-release.json"
DEPLOYMENT_RECEIPTS = {
    "staging": "https://utsc-career-navigator-staging.3601167166.workers.dev/deployment.json",
    "production": "https://utsc-career-navigator.3601167166.workers.dev/deployment.json",
}
STORE_PREFIX = "handoffs/v1/"
VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"
COMMIT = r"[a-f0-9]{40}"
SHA256 = r"[a-f0-9]{64}"
# A manual run waits up to ten minutes, which fits the 15-minute job limit.
DEPLOYMENT_CHECKS, DEPLOYMENT_CHECK_SECONDS = 20, 30
RECEIPT_FIELDS = ("datasetVersion", "contractCommit", "bundleSha256", "inventorySha256")


class Blocked(RuntimeError):
    """A release invariant failed."""


class Unavailable(RuntimeError):
    """An external service or command could not complete the check."""


class Waiting(RuntimeError):
    """Deployment evidence is temporarily unavailable or still pending."""


def checked(value, pattern, label):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise Blocked(f"Invalid {label}.")
    return value


def encode(document):
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()


def digest(document):
    canonical = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def agreed_pin(pin):
    checked(pin["datasetVersion"], VERSION, "dataset version")
    checked(pin["contractCommit"], COMMIT, "contract commit")
    for field in ("archiveSha256", "bundleSha256", "inventorySha256"):
        checked(pin[field], SHA256, field)
    return pin


def intent_key(batch):
    return f"{STORE_PREFIX}{batch}/intent.json"


def receipt_key(batch):
    return f"{STORE_PREFIX}{batch}/staging.json"


def make_intent(pin, baseline, reviewed_sha, run_url):
    return {
        "pin": pin,
        "productionBase": baseline,
        "approvalRef": pin["approvalRef"],
        "reviewedArchiveSha256": reviewed_sha,
        "sourceRun": run_url,
        "signedObject": f"approved/{pin['datasetVersion']}/{pin['inventorySha256']}.zip",
        "stagingHead": branch_name("staging", pin["datasetVersion"]),
    }


def validate_intent(intent, batch):
    try:
        pin = agreed_pin(intent["pin"])
        baseline = intent["productionBase"]
        agreed_pin(baseline["pin"])
        checked(baseline["commit"], COMMIT, "approval-time production commit")
        reviewed_sha = checked(intent["reviewedArchiveSha256"], SHA256, "reviewed ZIP digest")
        run_url = intent["sourceRun"]
        checked(run_url, r"https://github\.com/[\w.-]+/[\w.-]+/actions/runs/[0-9]+", "approval run")
        if (pin["datasetVersion"] != batch or not pin["approvalRef"]
                or intent != make_intent(pin, baseline, reviewed_sha, run_url)):
            raise Blocked("Handoff does not match its batch, approval or signed object.")
    except (KeyError, TypeError) as exc:
        raise Blocked("Incomplete handoff record.") from exc
    return intent


def branch_name(target, batch):
    return f"automation/data-{target}-{batch}"


def command(args, description, *, cwd=None, missing=None):
    try:
        result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unavailable(f"{description} could not complete.") from exc
    if result.returncode == 0:
        return result.stdout
    if missing and re.search(missing, result.stderr.decode(errors="replace")):
        return None
    raise Unavailable(f"{description} failed.")


class Store:
    def __init__(self, temporary):
        self.temporary = temporary
        checked(os.environ.get("AWS_ENDPOINT_URL"), r"https://[a-f0-9]{32}\.r2\.cloudflarestorage\.com",
                "private R2 endpoint")
        self.bucket = checked(os.environ.get("RELEASE_BUCKET"), r"[a-z0-9][a-z0-9.-]{1,62}",
                              "private release bucket")

    def aws(self, operation, *args, missing=None):
        return command(
            ["aws", "s3api", operation, "--bucket", self.bucket, *args, "--output", "json"],
            f"Private release R2 {operation}", missing=missing,
        )

    def batches(self):
        listing = json.loads(self.aws("list-objects-v2", "--prefix", STORE_PREFIX))
        pattern = re.compile(rf"{re.escape(STORE_PREFIX)}({VERSION})/intent\.json")
        return sorted(match[1] for item in (listing.get("Contents") or [])
                      if (match := pattern.fullmatch(item["Key"])))

    def read(self, key):
        path = self.temporary / "r2-object"
        result = self.aws("get-object", "--key", key, str(path),
                          missing=r"\((?:NoSuchKey|NotFound|404)\)")
        return None if result is None else path.read_bytes()

    def document(self, key):
        data = self.read(key)
        if data is None:
            return None
        try:
            return json.loads(data)
        except (UnicodeDecodeError, ValueError) as exc:
            raise Blocked("Private R2 handoff record is invalid JSON.") from exc

    def save_once(self, key, document):
        path = self.temporary / "r2-write.json"
        data = encode(document)
        path.write_bytes(data)
        if self.aws("put-object", "--key", key, "--body", str(path), "--if-none-match", "*",
                    missing=r"\((?:PreconditionFailed|412)\)") is None:
            if self.document(key) != document:
                raise Blocked("An immutable handoff already exists with different contents.")

    def verify_archive(self, intent):
        data = self.read(intent["signedObject"])
        if data is None or hashlib.sha256(data).hexdigest() != intent["pin"]["archiveSha256"]:
            raise Blocked("Private signed ZIP is missing or its SHA-256 differs from the approved handoff.")


class Website:
    def __init__(self, temporary):
        self.checkout = temporary / "website"

    def api(self, path, *, missing=False):
        raw = command(["gh", "api", f"repos/{WEBSITE}/{path}"], f"Website GitHub API ({path})",
                      missing=r"\bHTTP 404\b" if missing else None)
        return None if raw is None else json.loads(raw)

    def head(self, target):
        return checked(self.api(f"git/ref/heads/release/{target}")["object"]["sha"], COMMIT, "website commit")

    def pin(self, commit):
        return json.loads(base64.b64decode(self.api(f"contents/{PIN_PATH}?ref={commit}")["content"]))

    def pr(self, target, intent):
        branch = branch_name(target, intent["pin"]["datasetVersion"])
        prs = self.api(f"pulls?state=all&head={WEBSITE.split('/')[0]}:{branch}&per_page=10")
        if len(prs) > 1:
            raise Blocked(f"Multiple {target} PRs exist for the handoff branch.")
        if not prs:
            return None
        pr = prs[0]
        marker = f"<!-- utsc-data-handoff-v1:{digest(intent)} -->"
        if (pr["head"]["repo"] is None or pr["head"]["repo"]["full_name"] != WEBSITE
                or pr["head"]["ref"] != branch or pr["base"]["ref"] != f"release/{target}"
                or marker not in (pr["body"] or "").splitlines()
                or self.pin(pr["head"]["sha"]) != intent["pin"]
                or [file["filename"] for file in self.api(f"pulls/{pr['number']}/files?per_page=2")] != [PIN_PATH]):
            raise Blocked(f"Website {target} PR #{pr['number']} conflicts with the approved handoff.")
        return pr

    def ensure_pr(self, target, intent, before_create):
        if pr := self.pr(target, intent):
            return pr
        batch = intent["pin"]["datasetVersion"]
        branch = branch_name(target, batch)
        before_create()
        self.ensure_branch(branch, target, intent["pin"])
        before_create()
        marker = f"<!-- utsc-data-handoff-v1:{digest(intent)} -->"
        body = f"Promote the approved data archive for {batch}. The pin records the ZIP and inventory digests.\n\n{marker}"
        args = ["gh", "pr", "create", "--repo", WEBSITE, "--base", f"release/{target}", "--head", branch,
                "--title", f"Update {target} dataset to {batch}", "--body", body]
        if target == "production":
            args.append("--draft")
        try:
            command(args, f"Create {target} PR")
        except Unavailable:
            if pr := self.pr(target, intent):
                return pr
            raise
        if pr := self.pr(target, intent):
            return pr
        raise Unavailable(f"The new {target} PR is awaiting GitHub API visibility.")

    def ensure_branch(self, branch, target, pin):
        ref = f"refs/heads/{branch}"
        existing = self.api(f"git/ref/heads/{branch}", missing=True)
        if existing is None:
            if not self.checkout.exists():
                command(["gh", "auth", "setup-git", "--hostname", "github.com"], "Set up website Git credentials")
                command(["git", "init", str(self.checkout)], "Initialize website checkout")
            commit = self.head(target)
            remote = f"https://github.com/{WEBSITE}.git"
            self.git("fetch", "--no-tags", "--depth=1", remote, commit)
            self.git("switch", "--detach", commit)
            (self.checkout / PIN_PATH).write_bytes(encode(pin))
            self.git("add", "--", PIN_PATH)
            self.git("-c", "user.name=UTSC data release", "-c",
                     "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                     "commit", "-m", f"Update {target} dataset to {pin['datasetVersion']}")
            try:
                self.git("push", f"--force-with-lease={ref}:", remote, f"HEAD:{ref}")
            except Unavailable:
                existing = self.api(f"git/ref/heads/{branch}", missing=True)
                if existing is None:
                    raise
        if existing is not None:
            commit = checked(existing["object"]["sha"], COMMIT, "existing release branch commit")
            files = self.api(f"compare/{self.head(target)}...{commit}?per_page=1")["files"]
            if self.pin(commit) != pin or [file["filename"] for file in files] != [PIN_PATH]:
                raise Blocked(f"Website {target} branch already contains unexpected changes.")

    def git(self, *args):
        return command(["git", *args], f"Website Git {args[0]}", cwd=self.checkout)

    def deployment(self, target):
        data = command(["curl", "--fail", "--silent", "--max-time", "15", "--user-agent", "UTSC-Market-Review/1.0",
                        "--header", "Cache-Control: no-cache", DEPLOYMENT_RECEIPTS[target]],
                       f"Read live {target} metadata")
        try:
            return json.loads(data)
        except (UnicodeDecodeError, ValueError) as exc:
            raise Unavailable(f"Live {target} metadata is temporarily unreadable.") from exc

    def is_older_deployment(self, deployed, merged):
        comparison = self.api(f"compare/{deployed}...{merged}?per_page=1", missing=True)
        return comparison is not None and comparison["status"] == "ahead"

    def ready(self, pr):
        command(["gh", "pr", "ready", str(pr["number"]), "--repo", WEBSITE], "Mark production PR ready for review")


def production_base(website, intent):
    baseline = intent["productionBase"]
    if website.head("production") != baseline["commit"] or website.pin(baseline["commit"]) != baseline["pin"]:
        raise Blocked("Production branch has moved since approval. Review a new candidate against the current baseline.")


def check_pr_state(pr, target):
    if pr["state"] == "closed" and not pr["merged_at"]:
        raise Blocked(f"{target.capitalize()} PR #{pr['number']} was closed without merge.")


def ensure_staging(store, website, intent):
    batch = intent["pin"]["datasetVersion"]
    bound = store.document(receipt_key(batch))
    pr = website.pr("staging", intent)
    if bound is not None and (pr is None or bound != staging_binding(intent, pr)):
        raise Blocked("The staging PR differs from the immutable handoff binding.")
    if pr is None:
        production_base(website, intent)
        store.verify_archive(intent)
        pr = website.ensure_pr("staging", intent, lambda: production_base(website, intent))
    check_pr_state(pr, "staging")
    return pr


def staging_binding(intent, pr):
    return {"intentSha256": digest(intent), "pullRequest": pr["number"]}


def pr_link(pr):
    return f"[UTSC #{pr['number']}](https://github.com/{WEBSITE}/pull/{pr['number']})"


def start(store, website):
    temporary = Path(os.environ["RUNNER_TEMP"])
    pin = json.loads((temporary / "release/production-release.json").read_bytes())
    base = {"commit": (temporary / "production-commit.txt").read_text().strip(),
            "pin": json.loads((temporary / "current-pin.json").read_bytes())}
    run_url = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    intent = make_intent(pin, base, os.environ["REVIEWED_SHA"], run_url)
    batch = checked(pin["datasetVersion"], VERSION, "batch")
    validate_intent(intent, batch)
    store.save_once(intent_key(batch), intent)
    pr = ensure_staging(store, website, intent)
    summary(f"### Batch {batch} — staging PR {pr_link(pr)}\n\n"
            "Review and merge this PR through the protected staging branch. "
            "After staging deploys the merge, the continuation can open a production PR for separate review.")
    try:
        store.save_once(receipt_key(batch), staging_binding(intent, pr))
    except Unavailable:
        summary("The staging PR itself retains the handoff link. Continuation can recover it by batch.")


def resume(store, website, batch):
    intent = store.document(intent_key(batch))
    if intent is None:
        raise Blocked("No approved handoff exists for this batch.")
    validate_intent(intent, batch)
    staging = ensure_staging(store, website, intent)
    production = website.pr("production", intent)
    if production is not None:
        check_pr_state(production, "production")
        if not production["draft"]:
            return f"Production PR {pr_link(production)} already exists for staging {pr_link(staging)}."
    production_base(website, intent)
    if not staging["merged_at"]:
        return f"Pending staging review and merge at {pr_link(staging)}."

    def before_production_review():
        require_staging(website, intent, staging)
        require_live_production_base(website, intent)
        production_base(website, intent)

    try:
        before_production_review()
        store.verify_archive(intent)
        if production is None:
            production = website.ensure_pr("production", intent, before_production_review)
        check_pr_state(production, "production")
        if production["draft"]:
            before_production_review()
            website.ready(production)
    except Waiting as exc:
        return str(exc)
    return f"Review production PR {pr_link(production)} after staging {pr_link(staging)}."


def resume_after_deployment(store, website, batch):
    """Wait for the staging site to finish deploying a merge that was just made."""
    for _ in range(DEPLOYMENT_CHECKS):
        outcome = resume(store, website, batch)
        if not outcome.startswith(("Pending staging deployment", "Pending live")):
            break
        time.sleep(DEPLOYMENT_CHECK_SECONDS)
    return outcome


def require_staging(website, intent, staging):
    merge = checked(staging["merge_commit_sha"], COMMIT, "staging merge commit")
    if website.pin(merge) != intent["pin"]:
        raise Blocked("The staging merge commit contains a different release pin.")
    try:
        online = website.deployment("staging")
    except Unavailable as exc:
        raise Waiting(f"Pending live staging metadata for {pr_link(staging)}.") from exc
    if not isinstance(online, dict) or online.get("target") != "staging":
        raise Blocked("Live metadata does not identify the staging target.")
    deployed = checked(online.get("codeCommit"), COMMIT, "live staging commit")
    if deployed != merge:
        if website.head("staging") == merge and website.is_older_deployment(deployed, merge):
            raise Waiting(f"Pending staging deployment of the merge from {pr_link(staging)}.")
        raise Blocked(f"Live staging commit does not match the merge from {pr_link(staging)}.")
    for field in RECEIPT_FIELDS:
        if online.get(field) != intent["pin"][field]:
            raise Blocked(f"Live staging {field} differs from the approved release at {pr_link(staging)}.")


def require_live_production_base(website, intent):
    try:
        online = website.deployment("production")
    except Unavailable as exc:
        raise Waiting("Pending live production baseline metadata.") from exc
    baseline = intent["productionBase"]
    if (not isinstance(online, dict) or online.get("target") != "production"
            or online.get("codeCommit") != baseline["commit"]
            or any(online.get(field) != baseline["pin"][field] for field in RECEIPT_FIELDS)):
        raise Blocked("Live production differs from the approval-time baseline.")


def summary(message):
    print(message)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(message + "\n\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("start")
    modes.add_parser("resume").add_argument("--batch")
    args = parser.parse_args()
    try:
        with TemporaryDirectory() as directory:
            temporary = Path(directory)
            checked(os.environ.get("GH_TOKEN"), r"\S+", "website PR credential")
            store = Store(temporary)
            website = Website(temporary)
            if args.mode == "start":
                start(store, website)
                return 0
            batches = [checked(args.batch, VERSION, "batch")] if args.batch is not None else store.batches()
            if not batches:
                summary("No approved website handoffs found.")
            failed = False
            for batch in batches:
                try:
                    check = resume if args.batch is None else resume_after_deployment
                    summary(f"- **{batch}** — {check(store, website, batch)}")
                except Blocked as exc:
                    summary(f"- **{batch}** — Stopped. {exc}")
                    failed |= args.batch is not None
                except Unavailable as exc:
                    summary(f"- **{batch}** — Could not check this batch. {exc} Retry on the next check.")
                    failed = True
            return int(failed)
    except (Blocked, Unavailable) as exc:
        summary(f"Website handoff stopped. {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
