"""Prepare a Cloudflare release pin from a validated, approved D7 package."""

import argparse
import hashlib
import json
import re
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from src.export_bundle import ExpiredOpportunityError, validate_package


def prepare_release(package: Path, current_pin: Path, output: Path, *, publication_contract_commit=None) -> dict:
    """Write the private ZIP and the matching website pin into a new directory."""
    bundle = validate_package(package, for_publication=True)
    attestation = json.loads((package / "release_attestation.json").read_text(encoding="utf-8"))
    pin = json.loads(current_pin.read_text(encoding="utf-8"))
    if not re.fullmatch(r"[0-9a-f]{40}", pin["contractCommit"]):
        raise ValueError("The website pin does not identify a valid contract commit.")

    if any("first_published_at" in row for row in bundle["opportunities"]):
        if not publication_contract_commit or not re.fullmatch(r"[0-9a-f]{40}", publication_contract_commit):
            raise ValueError("A separately approved exact publication contract commit is required")
        pin["contractCommit"] = publication_contract_commit
    elif publication_contract_commit is not None:
        raise ValueError("Cannot change the contract pin for an untracked package")
    version = bundle["manifest"]["dataset_version"]
    if tuple(map(int, version.split("."))) <= tuple(map(int, pin["datasetVersion"].split("."))):
        raise ValueError("The approved dataset must be newer than the website pin.")

    output = output.resolve()
    if output.is_relative_to(package.resolve()):
        raise ValueError("Release output must be outside the validated package.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        stage = Path(temporary) / "release"
        stage.mkdir()
        archive_path = stage / "release.zip"
        with ZipFile(archive_path, "w") as archive:
            for path in sorted(package.iterdir()):
                archive.writestr(ZipInfo(path.name), path.read_bytes(), compress_type=ZIP_DEFLATED)
        inventory = hashlib.sha256((package / "SHA256SUMS.txt").read_bytes()).hexdigest()
        pin.update(
            datasetVersion=version,
            bundleSha256=hashlib.sha256((package / "bundle.json").read_bytes()).hexdigest(),
            inventorySha256=inventory,
            archiveSha256=hashlib.sha256(archive_path.read_bytes()).hexdigest(),
            approvalRef=attestation["approval_ref"],
        )
        key = f"approved/{version}/{inventory}.zip"
        (stage / "production-release.json").write_text(
            json.dumps(pin, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (stage / "object-key.txt").write_text(key + "\n", encoding="ascii")
        if output.exists():
            raise FileExistsError(output)
        stage.rename(output)
    return pin


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("current_pin", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--publication-contract-commit")
    args = parser.parse_args()
    try:
        prepare_release(args.package, args.current_pin, args.output, publication_contract_commit=args.publication_contract_commit)
    except ExpiredOpportunityError as error:
        print(error)
        raise SystemExit(42) from error


if __name__ == "__main__":
    main()
