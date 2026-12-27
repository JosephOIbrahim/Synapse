"""Reproducible Windows Setup builder. Tool download/install is explicit."""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from build_payload import ROOT, build
from synapse_setup import native_policy
from synapse_setup.moneta_grant import license_policy
from synapse_setup.safety import SetupError, digest, json_bytes


def license_window(payload, synapse_license):
    """The text a person accepts in Setup: SYNAPSE's license, then what comes with it.

    Build records (hashes, inventories, provenance) stay in the files that are installed.
    """
    parts = [synapse_license.rstrip()]
    moneta, native = payload["moneta"], payload["native"]
    if moneta or native:
        parts.append("PARTS THAT COME WITH SYNAPSE UNDER THEIR OWN LICENSE\n\n"
                     "File names below are inside SYNAPSE's folder, under versions, in the folder of the installed version.")
    if moneta:
        text = (f"Moneta {moneta['version']}, the memory library, with its USD schema\n\n"
                f"License: {moneta['license']}, by its copyright holder's written grant of {moneta['grant_date']} "
                "for the copy in SYNAPSE.\n")
        if moneta["source_license"] != moneta["license"]:
            text += (f"Moneta's own project file still says \"{moneta['source_license']}\". "
                     "For the copy in SYNAPSE, the grant applies.\n")
        parts.append(text + "License text: below, and in dependencies/moneta/LICENSE-NOTICE.txt")
    if native:
        folders = sorted({name.split("/")[1] for name in native_policy.policy()["manifest"]["files"]
                          if name.startswith("third_party/")})
        crates = ", ".join(" ".join(folder.rsplit("-", 1)) for folder in folders)
        parts.append(f"Moneta native {native['version']}, a compiled part that Moneta can use\n\n"
                     f"License: {native['license']}, by the same copyright holder's written grant of {native['grant_date']}. "
                     f"Its own project file says \"{native['source_license']}\" too.\n"
                     "License text: below, and in dependencies/moneta-native/owner-grant/moneta-MIT.txt\n\n"
                     f"It was built with these Rust libraries by other authors: {crates}. "
                     "Their license texts are in dependencies/moneta-native/third_party. "
                     "Those of the Rust standard library are in dependencies/moneta-native/toolchain.")
    if moneta or native:
        parts.append(license_policy(ROOT / "installer")["license_text"].strip())
    parts.append("The other parts by other authors, and their licenses, are listed in NOTICE, "
                 "THIRD_PARTY_NOTICES.md and DEPENDENCIES.txt.")
    return "\n\n\n".join(parts) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--downloads", type=Path, required=True)
    parser.add_argument("--iscc", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--moneta-bundle", type=Path)
    parser.add_argument("--moneta-sha256")
    parser.add_argument("--native-bundle", type=Path)
    parser.add_argument("--native-sha256")
    parser.add_argument("--test-build", action="store_true")
    parser.add_argument("--label", help="with --test-build: a word in the file's name, for builds that share a version")
    args = parser.parse_args()
    if args.label is not None and not (args.test_build and re.fullmatch(r"[a-z0-9]{1,24}", args.label)):
        parser.error("--label takes lowercase letters and digits, and only with --test-build")
    lock = json.loads((ROOT / "installer/toolchain.lock.json").read_text())
    python_zip = args.downloads / lock["python"]["filename"]
    if digest(python_zip.read_bytes()) != lock["python"]["sha256"]:
        raise SetupError("Embedded Python archive does not match toolchain.lock.json.")
    version_check = subprocess.run([str(args.iscc), "--version"], capture_output=True, text=True)
    if "7.1.0" not in version_check.stdout + version_check.stderr:
        raise SetupError("The reproducible build requires Inno Setup 7.1.0.")
    args.output.resolve().mkdir(parents=True, exist_ok=True)
    # Each invocation gets a new empty staging directory. Never recursively
    # delete an earlier build or accidentally include its stale helper files.
    stage = Path(tempfile.mkdtemp(prefix="test-stage-" if args.test_build else "stage-", dir=args.output.resolve()))
    maintenance = stage / "maintenance"
    stage.mkdir(parents=True, exist_ok=True)
    maintenance.mkdir(exist_ok=True)
    with zipfile.ZipFile(python_zip) as archive:
        archive.extractall(maintenance / "python")
    (maintenance / "python/python313._pth").write_text("python313.zip\n.\n..\n", encoding="utf-8")
    shutil.copyfile(ROOT / "installer/setup_cli.py", maintenance / "setup_cli.py")
    shutil.copytree(ROOT / "installer/synapse_setup", maintenance / "synapse_setup", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copyfile(ROOT / "installer/windows/getting-started.html", maintenance / "getting-started.html")
    shutil.copyfile(ROOT / "installer/moneta_license.json", maintenance / "synapse_setup/moneta_license.json")
    shutil.copyfile(ROOT / "installer/native_artifact.json", maintenance / "synapse_setup/native_artifact.json")
    shutil.copytree(ROOT / "installer/licenses", maintenance / "synapse_setup/licenses")
    helper_files = {p.relative_to(maintenance).as_posix(): digest(p.read_bytes())
                    for p in sorted(maintenance.rglob("*")) if p.is_file()}
    (maintenance / "maintenance-manifest.json").write_bytes(json_bytes({"schema": "synapse-maintenance-1", "files": helper_files}))
    payload = build(stage / "payload.zip", args.downloads, args.moneta_bundle, args.moneta_sha256,
                    native_bundle=args.native_bundle, native_sha256=args.native_sha256)
    license_text = license_window(payload, (ROOT / "LICENSE").read_text(encoding="utf-8"))
    tested = " and ".join(payload["tested_houdini_builds"])
    (stage / "license.txt").write_text(license_text, encoding="utf-8-sig")
    (stage / "before.txt").write_text(
        f"SYNAPSE {payload['version']}{' test build ' + args.label if args.label else ''}\n\nValidation targets: Windows, Houdini {tested}, Python 3.13.\n\n"
        "This setup installs SYNAPSE for your Windows account. It includes the model SDK, WebSocket support and file locking. Houdini provides Qt and OpenUSD.\n\n"
        + (f"Moneta {payload['moneta']['version']} memory and its USD schema are bundled under the {payload['moneta']['license']} License by the copyright holder's written grant ({payload['moneta']['grant_date']}). Its license text is on the license page.\n\n" if payload["moneta"] else "JSONL project memory is included. Optional Moneta is not bundled in this build.\n\n")
        + ("A verified optional native artifact is included. Fresh supported installations enable it only after actual disposable headless Houdini checks. Existing OFF choices are preserved; unsupported hosts remain OFF. Failed native qualification does not activate an ON package.\n\n" if payload["native"] else "No native artifact is bundled. Fresh installations keep native mode OFF; an existing ON setting requires a verified compatible local artifact and execution checks.\n\n")
        + "Save and close Houdini before installing, upgrading or uninstalling. Setup never terminates Houdini.\n\n"
        "You will connect a model after installation. No model, API key or internet connection is required by Setup.\n\n"
        "This installer is unsigned. Verify its published checksum before running it.\n", encoding="utf-8-sig")
    command = [str(args.iscc.resolve()), "--quiet", "/DStageDir=" + str(stage), "/DAppVersion=" + payload["version"]]
    if args.test_build:
        command.append("/DTestBuild=1")
    command.append(str(ROOT / "installer/windows/Synapse.iss"))
    subprocess.run(command, check=True)
    filename = f"SYNAPSE-{payload['version']}-{'TestSetup' if args.test_build else 'Setup'}.exe"
    exe = stage.parent / "output" / filename
    if args.label:
        exe = exe.replace(exe.with_name(f"SYNAPSE-{payload['version']}-{args.label}-TestSetup.exe"))
    report = {"installer": str(exe), "installer_sha256": digest(exe.read_bytes()), "signing": "unsigned",
              "test_build": args.test_build, "payload": payload, "toolchain": lock,
              "maintenance_files": helper_files}
    if args.label:
        report["label"] = args.label
    (exe.with_suffix(".build.json")).write_bytes(json_bytes(report))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
