#!/usr/bin/env python3
"""Verify and publish an existing ATC draft from the trusted release workflow."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import quote
from urllib.request import urlopen

ATC = "clickety-clacks/tightbeam-atc"
TIGHTBEAM = "clickety-clacks/tightbeam"
SHA = re.compile(r"[0-9a-f]{40}")
TAG = re.compile(r"v(\d+\.\d+\.\d+)\+(\d+)")
COMPAT = "Compatible with Tightbeam:"
ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(*args, cwd=ROOT):
    return subprocess.check_output(args, cwd=cwd)


def public_read(url):
    with urlopen(url, timeout=60) as response:
        return response.read(), response.headers.get("Link", "")


def authenticated_api(path, *, pages=False):
    args = ["gh", "api"]
    if pages:
        args.extend(["--paginate", "--slurp"])
    response = json.loads(run(*args, path))
    return [entry for page in response for entry in page] if pages else response


def api(path, *, pages=False):
    if not path.startswith(f"repos/{TIGHTBEAM}/"):
        return authenticated_api(path, pages=pages)
    if os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"):
        try:
            return authenticated_api(path, pages=pages)
        except subprocess.CalledProcessError:
            # A repository-scoped token can be refused by another repository.
            # Its release metadata is public and can still be read anonymously.
            pass
    url = f"https://api.github.com/{path}"
    result = []
    while url:
        data, links = public_read(url)
        page = json.loads(data)
        if not pages:
            return page
        result.extend(page)
        next_page = re.search(r'<([^>]+)>; rel="next"', links)
        url = next_page[1] if next_page else None
    return result


def commit(repo, ref):
    return api(f"repos/{repo}/commits/{quote(ref, safe='')}")["sha"]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def asset(release, name, repo):
    matches = [item for item in release["assets"] if item["name"] == name]
    require(len(matches) == 1, f"Expected exactly one asset named {name}")
    item = matches[0]
    if repo == TIGHTBEAM:
        data, _ = public_read(item["browser_download_url"])
    else:
        data = run("gh", "api", "-H", "Accept: application/octet-stream",
                   f"repos/{repo}/releases/assets/{item['id']}")
    require(item.get("digest") == "sha256:" + digest(data), f"Asset digest mismatch: {name}")
    return data


def checked_asset(release, name, repo):
    sums = asset(release, "SHA256SUMS", repo).decode().splitlines()
    matches = [line.split()[0] for line in sums
               if len(line.split()) == 2 and line.split()[1].lstrip("*") == name]
    data = asset(release, name, repo)
    require(matches == [digest(data)], f"SHA256SUMS does not match {name}")
    return data


def published(releases):
    return sorted((r for r in releases if not r["draft"] and not r["prerelease"]
                   and r["published_at"]), key=lambda r: (r["published_at"], r["id"]), reverse=True)


def window(releases):
    selected = []
    versions = set()
    for release in published(releases):
        match = TAG.fullmatch(release["tag_name"])
        require(match, "Expected a version and build in each selected Tightbeam release tag")
        version = match[1]
        if version in versions:
            continue
        selected.append(release)
        versions.add(version)
        if len(selected) == 2:
            return selected
    raise ValueError("Expected current and preceding distinct published Tightbeam versions")


def package_identity(release):
    tag = release["tag_name"]
    version, build = TAG.fullmatch(tag).groups()
    provenance = json.loads(asset(release, "release-provenance.json", TIGHTBEAM))
    source = commit(TIGHTBEAM, tag)
    name = f"tightbeam-{version}-linux-x86_64-{source[:7]}.tgz"
    require(provenance["repository"] == TIGHTBEAM and provenance["tag"] == tag
            and provenance["commit"] == source and provenance["checksums"] == "SHA256SUMS"
            and provenance["assets"].count(name) == 1, f"Package provenance mismatch: {tag}")
    packages = [a for a in release["assets"] if a["name"] == name]
    require(len(packages) == 1 and re.fullmatch(r"sha256:[0-9a-f]{64}", packages[0]["digest"]),
            f"Missing or conflicting published package identity: {tag}")
    return {"tag": tag, "release_id": release["id"], "version": version, "build": build,
            "gateway_source": source, "package": name, "sha256": packages[0]["digest"][7:]}


def candidate(release_id):
    release = api(f"repos/{ATC}/releases/{release_id}")
    tag, source = release["tag_name"], release["target_commitish"]
    require(release["draft"] and not release["prerelease"] and re.fullmatch(r"v\d+\.\d+\.\d+", tag)
            and SHA.fullmatch(source), "Expected a stable draft pinned to a full source commit")
    require(checked_asset(release, "SOURCE_COMMIT", ATC).decode().strip() == source,
            "Draft source asset differs from the candidate commit")
    # Test only integrated source. The draft may predate the workflow itself.
    subprocess.run(["git", "merge-base", "--is-ancestor", source, "origin/main"], cwd=ROOT, check=True)
    archive = f"tightbeam-atc-{tag[1:]}.tar.gz"
    package = checked_asset(release, archive, ATC)
    expected_tar = run("git", "archive", "--format=tar", f"--prefix={archive[:-7]}/", source)
    require(gzip.decompress(package) == expected_tar, "Draft archive differs from the candidate source")
    existing_tag = subprocess.run(["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}"],
                                  cwd=ROOT, text=True, capture_output=True)
    require(existing_tag.returncode != 0 or existing_tag.stdout.strip() == source,
            "Draft tag points to a different source commit")
    return release, {"source": source, "release_id": release["id"], "tag": tag,
                     "archive_sha256": digest(package)}


def breaking_signals(before, after):
    # The endpoint help table is a documented client surface. Behavioral breaks
    # outside removed endpoints still require release reviewer assessment.
    def routes(source):
        text = run("git", "show", f"{source}:server/tb-atc-api.py").decode()
        return set(re.findall(r'"method": "(GET|POST|DELETE)", "path": "([^"]+)"', text))
    old, new = routes(before), routes(after)
    require(old and new, "Could not inspect the documented endpoint surface")
    return [f"Removed endpoint {method} {route}" for method, route in sorted(old - new)]


def notes_with_compatibility(body, tags, signals):
    lines = body.splitlines()
    claims = [(i, line.strip()) for i, line in enumerate(lines) if line.strip().startswith(COMPAT)]
    generated = f"{COMPAT} {', '.join(tags)}"
    require(not claims or len(claims) == 1 and claims[0][1] == generated,
            "Compatibility claim conflicts with successful CI evidence")
    headings = [i for i, line in enumerate(lines) if re.fullmatch(r"#{1,6}\s+Breaking changes", line)]
    require(len(headings) == 1, "Expected exactly one Breaking changes section")
    start = headings[0] + 1
    end = next((i for i in range(start, len(lines)) if re.match(r"^#{1,6}\s", lines[i])), len(lines))
    entries = [entry for line in lines[start:end] if (entry := line.strip().lstrip("-*+ ").strip())]
    require(entries, "Breaking changes section is empty")
    if signals:
        # Require a real entry, not a placeholder or boilerplate statement.
        placeholders = re.compile(
            r"^(?:none|n/?a|tbd|unknown|unverified|not applicable)[.!]?$"
            r"|\b(?:no|without) (?:known |detected |identified )?breaking changes?\b"
            r"|\bbreaking changes? (?:are |were )?(?:unknown|unverified|not detected)\b", re.I)
        require(not any(placeholders.search(entry) for entry in entries),
                "Detected breaking changes require a substantive entry")
        for signal in signals:
            endpoint = signal.removeprefix("Removed endpoint ")
            require(any(endpoint in re.sub(r"`", "", entry) and len(entry.split()) >= 4
                        for entry in entries),
                    f"Detected breaking changes require a substantive entry for {endpoint}")

    return body if claims else generated + "\n\n" + body


def verify_evidence(evidence, draft, packages):
    require(evidence == {"candidate": draft, "successful_interop": packages},
            "Missing, wrong, or conflicting compatibility evidence for this draft and release window")


def review_token(draft, body, signals, packages, previous):
    bound = {"draft": draft, "notes": body, "detected": signals, "tested": packages,
             "previous_release": previous}
    return f"ATC release review: {draft['tag']} {digest(json.dumps(bound, sort_keys=True).encode())}"


def verify_review(comments, token, excluded, selected):
    for comment in comments:
        reviewer = comment["user"]
        if (comment["body"].strip() == token and reviewer["type"] == "User"
                and reviewer["login"].lower() == selected
                and selected not in excluded):
            return comment["html_url"]
    raise ValueError("Missing independent release reviewer sign-off for these notes and evidence")


def verify_interop_log(text, package, returncode):
    marker = "ATC_INTEROP_EVIDENCE="
    records = [json.loads(line.split(marker, 1)[1]) for line in text.splitlines() if marker in line]
    require(returncode == 0 and len(records) == 1,
            f"Scratch interoperability did not pass: {package['tag']}")
    evidence = records[0]
    runtime = evidence["gateway"]
    require(evidence["gatewaySource"] == package["gateway_source"]
            and runtime["version"] == package["version"] and runtime["build"] == int(package["build"])
            and len(runtime["sha"]) >= 7 and package["gateway_source"].startswith(runtime["sha"])
            and evidence["collectionsComplete"] is True and evidence["orgWideSubscription"] is True
            and evidence["sessionHistoriesExercised"] is True and evidence["protocolVersion"] == 2,
            f"Wrong or incomplete interoperability evidence: {package['tag']}")


def test_candidate(draft, releases, packages, output):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        source = tmp / "candidate"
        subprocess.run(["git", "worktree", "add", "--detach", str(source), draft["source"]],
                       cwd=ROOT, check=True)
        try:
            require(run("git", "rev-parse", "HEAD", cwd=source).decode().strip() == draft["source"],
                    "Wrong ATC checkout")
            for release, package in zip(releases, packages, strict=True):
                name = package["package"]
                data = checked_asset(release, name, TIGHTBEAM)
                require(digest(data) == package["sha256"], f"Package changed: {name}")
                archive = tmp / name
                archive.write_bytes(data)
                extracted = tmp / package["tag"]
                extracted.mkdir()
                subprocess.run(["tar", "-xzf", archive, "-C", extracted], check=True)
                gateways = list(extracted.glob("*/bin/tightbeam-gateway"))
                require(len(gateways) == 1, f"Unexpected package layout: {name}")
                environment = {key: value for key, value in os.environ.items()
                               if key not in {"GH_TOKEN", "GITHUB_TOKEN"}}
                log = tmp / "interop.log"
                with log.open("w") as stream:
                    result = subprocess.run(["./scripts/test-interop.sh", gateways[0].parent.parent,
                                             package["gateway_source"], package["build"],
                                             package["version"]], cwd=source, env=environment,
                                            stdout=stream, stderr=subprocess.STDOUT)
                text = log.read_text()
                print(text, end="", flush=True)
                verify_interop_log(text, package, result.returncode)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(source)], cwd=ROOT, check=True)
    output.write_text(json.dumps({"candidate": draft, "successful_interop": packages}, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["prepare", "test", "preview", "publish"])
    parser.add_argument("release_id", type=int)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--review-pr", type=int)
    parser.add_argument("--reviewer")
    args = parser.parse_args()
    if args.phase == "test":
        require(args.candidate and args.candidate.is_file(), "Missing prepared draft identity")
        draft = json.loads(args.candidate.read_text())
        require(draft["release_id"] == args.release_id and SHA.fullmatch(draft["source"]),
                "Wrong prepared draft identity")
    else:
        release, draft = candidate(args.release_id)
    if args.phase == "prepare":
        args.evidence.write_text(json.dumps(draft, indent=2) + "\n")
        return

    releases = window(api(f"repos/{TIGHTBEAM}/releases?per_page=100", pages=True))
    packages = [package_identity(item) for item in releases]
    if args.phase == "test":
        test_candidate(draft, releases, packages, args.evidence)
        return

    require(args.evidence.is_file(), "Missing compatibility CI evidence")
    verify_evidence(json.loads(args.evidence.read_text()), draft, packages)
    previous = published(api(f"repos/{ATC}/releases?per_page=100", pages=True))[0]["tag_name"]
    signals = breaking_signals(commit(ATC, previous), draft["source"])
    body = notes_with_compatibility(release["body"] or "", [p["tag"] for p in packages], signals)
    token = review_token(draft, body, signals, packages, previous)
    print(body)
    print("\nDetected breaking changes:", ", ".join(signals) or "none")
    print(token)
    if args.phase == "preview":
        return

    require(os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.environ.get("GITHUB_REF") == "refs/heads/main"
            and os.environ.get("GITHUB_REPOSITORY") == ATC, "Use the main release workflow to publish")
    require(args.review_pr and args.reviewer, "Missing release review pull request or designated reviewer")
    pr = api(f"repos/{ATC}/pulls/{args.review_pr}")
    require(pr["merged"] and pr["base"]["ref"] == "main"
            and pr["merge_commit_sha"] == draft["source"], "Review pull request does not establish the candidate")
    excluded = {name.lower() for name in [release["author"]["login"], pr["user"]["login"],
               os.environ["GITHUB_ACTOR"], os.environ["GITHUB_TRIGGERING_ACTOR"]]}
    comments = api(f"repos/{ATC}/issues/{args.review_pr}/comments?per_page=100", pages=True)
    review = verify_review(comments, token, excluded, args.reviewer.lower())
    print(f"Release reviewer sign-off: {review}", flush=True)
    result = json.loads(subprocess.check_output(
        ["gh", "api", "--method", "PATCH", f"repos/{ATC}/releases/{args.release_id}",
         "--input", "-"], input=json.dumps({"body": body, "draft": False}).encode(), cwd=ROOT))
    require(not result["draft"] and result["tag_name"] == draft["tag"],
            "Publication did not return the expected release")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, IndexError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Release gate refused: {error}") from None
