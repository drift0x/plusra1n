"""Exact reference gates. No approximate or silently substituted kernel."""

from .console import say

import shutil
import tempfile
from pathlib import Path

from .core import Project, digest_file, load_json, publish_directory, require, save_json
from .firmware import resource
from .img4 import split_image


def pinned(project: Project, expected, actual: str, key: str, message: str) -> bool:
    """Enforce a pinned hash, or record it when a research target has not pinned it yet."""
    if expected is None:
        require(project.research, f"No pinned hash for {key}. " + message)
        project.research_record(key, actual)
        say(f"RESEARCH: {key} is unpinned; observed {actual[:16]}... recorded in research-observed.json", 'warning')
        return False
    require(actual == expected, message)
    return True


def pristine_bootstrap_input(project: Project) -> bool:
    """True when the target uses the phone's stock kernel as a PRISTINE donor (N66: NT1)."""
    lock = load_json(project.profile_path("kernel-reference.json"))
    return lock.get("input_recipes", {}).get("iphone7_bootstrap", {}).get("mode") == "pristine"


def bootstrap_donor_folder(project: Project) -> Path:
    """Where the SSHRD-patched bootstrap donor lives.

    The iPhone 7 keeps its historical path. A target whose iphone7_bootstrap input is pristine
    stores that pristine input in kernel-inputs/iphone7_bootstrap (prepare_research_input), so the
    SSHRD-patched donor gets its own folder and never collides with it."""
    if pristine_bootstrap_input(project):
        return project.work / "kernel-inputs/iphone7_bootstrap-sshrd"
    return project.work / "kernel-inputs/iphone7_bootstrap"


def prepare_bootstrap_donor(project: Project) -> dict:
    """Apply SSHRD changes once and require the exact historical 15.6 donor."""
    source = resource(project, "iphone7_bootstrap", "KernelCache")
    lock = load_json(project.profile_path("kernel-reference.json"))
    separate = pristine_bootstrap_input(project)
    # On a pristine-input target, research_input_raw_sha256.iphone7_bootstrap pins the PRISTINE
    # NT1 input, not this patched donor, so the donor has its own (optional) pin and record key.
    expected = lock.get("sshrd_donor_raw_sha256") if separate else lock["research_input_raw_sha256"]["iphone7_bootstrap"]
    observed_key = ("kernel-input/iphone7_bootstrap-sshrd/raw_sha256" if separate
                    else "kernel-input/iphone7_bootstrap/research_input_raw_sha256")
    destination = bootstrap_donor_folder(project)
    if destination.exists():
        record = load_json(destination / "receipt.json")
        require(record.get("kind") == "sshrd-patched-donor" and "files" in record,
                f"{destination} does not hold an SSHRD-patched donor. Move it aside and rerun.")
        require(record["source_sha256"] == digest_file(source, ("sha256",))["sha256"], "Bootstrap donor source changed.")
        for name, hashes in record["files"].items():
            require(Path(name).name == name, "Unexpected donor artifact path.")
            require(digest_file(destination / name, ("sha256",)) == hashes, f"Bootstrap donor artifact changed: {name}")
        require(record["patched_sha256"] == (expected if expected is not None else record["patched_sha256"]) and
                (expected is not None or project.research), "Cached patched donor is not the historical bootstrap donor.")
        return record
    destination.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".donor-", dir=destination.parent))
    try:
        raw, patched, patch = work / "kernel.source.raw", work / "kernel.sshrd.raw", work / "kernel.bpatch"
        project.run([project.tool("img4"), "-i", source, "-o", raw])
        pinned(project, lock["input_recipes"]["iphone7_bootstrap"]["pristine_raw_sha256"], digest_file(raw, ("sha256",))["sha256"],
               "kernel-input/iphone7_bootstrap/pristine_raw_sha256", "The pristine bootstrap kernel does not match the pinned input.")
        project.run([project.tool("KPlooshFinder"), raw, patched])
        actual = digest_file(patched, ("sha256",))["sha256"]
        matched = pinned(project, expected, actual, observed_key,
                         "The SSHRD-patched bootstrap donor differs from the historical donor. Stop before transplanting drivers.")
        project.run([project.tool("kerneldiff"), raw, patched, patch])
        source_info = next(s for s in project.sources if s["role"] == "iphone7_bootstrap")
        record = {"kind": "sshrd-patched-donor", "version": source_info["version"], "build": source_info["build"],
                  "source_sha256": digest_file(source, ("sha256",))["sha256"],
                  "pristine_raw_sha256": digest_file(raw, ("sha256",))["sha256"],
                  "patched_sha256": actual, "historical_donor_match": matched,
                  "patcher_sha256": digest_file(Path(project.tool("KPlooshFinder")), ("sha256",))["sha256"],
                  "files": {path.name: digest_file(path, ("sha256",)) for path in [raw, patched, patch]}}
        save_json(work / "receipt.json", record)
        publish_directory(work, destination)
        project.record("bootstrap-donor", {"folder": str(destination), "patched_sha256": actual,
                                           "historical_donor_match": matched})
        say(f"{source_info['version']} SSHRD-patched donor " + ("rebuilt; byte-identical to the historical research input." if matched
            else "prepared (unpinned research input)."), 'success')
        return record
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def prepare_research_input(project: Project, role: str) -> dict:
    """Normalize each source exactly as it was used in the research pipeline."""
    lock = load_json(project.profile_path("kernel-reference.json"))
    if role == "iphone7_bootstrap" and lock.get("input_recipes", {}).get(role, {}).get("mode") != "pristine":
        # The iPhone 7 chain uses its SSHRD-patched 15.6 donor. A target can instead
        # declare the phone's own stock kernel as a pristine donor (N66: NT1).
        return prepare_bootstrap_donor(project)
    require(role in {"ipad_target", "iphone8_donor", "iphone7_bootstrap"}, "Unsupported kernel input role.")
    recipe = lock["input_recipes"][role]
    source = resource(project, role, "KernelCache")
    destination = project.work / "kernel-inputs" / role
    if destination.exists():
        record = load_json(destination / "receipt.json")
        require(record["source_sha256"] == digest_file(source, ("sha256",))["sha256"], "Kernel input source changed.")
        actual = digest_file(destination / "kernel.research.raw", ("sha256",))["sha256"]
        expected = lock["research_input_raw_sha256"][role]
        require(actual == (expected if expected is not None else record["raw_sha256"]), "Cached research kernel input changed.")
        return record
    destination.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".input-", dir=destination.parent))
    try:
        raw, result = work / "kernel.source.raw", work / "kernel.research.raw"
        project.run([project.tool("img4"), "-i", source, "-o", raw])
        pinned(project, recipe["pristine_raw_sha256"], digest_file(raw, ("sha256",))["sha256"],
               f"kernel-input/{role}/pristine_raw_sha256", "Pristine kernel input hash mismatch.")
        if recipe["mode"] == "KPlooshFinder":
            project.run([project.tool("KPlooshFinder"), raw, result])
        else:
            require(recipe["mode"] == "pristine", "Unknown kernel input transform.")
            shutil.copyfile(raw, result)
        actual = digest_file(result, ("sha256",))["sha256"]
        matched = pinned(project, lock["research_input_raw_sha256"][role], actual,
                         f"kernel-input/{role}/research_input_raw_sha256", "Normalized kernel does not match the historical research input.")
        record = {"role": role, "mode": recipe["mode"], "source_sha256": digest_file(source, ("sha256",))["sha256"],
                  "raw_sha256": actual, "historical_input_match": matched}
        save_json(work / "receipt.json", record)
        publish_directory(work, destination)
        project.record("kernel-input-" + role, record)
        say(f"Kernel input {'verified' if matched else 'prepared (unpinned)'}: {role}, transform={recipe['mode']}.", 'success')
        return record
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def import_reference(project: Project, source: Path):
    """Development bridge while the research builders are being made standalone.

    This accepts only the frozen local artifact, never an arbitrary patched kernel.
    It is not represented as a clean-IPSW rebuild and is not redistributable input.
    """
    lock = load_json(project.profile_path("kernel-reference.json"))
    require(source.is_file(), f"Kernel reference does not exist: {source}")
    hashes = digest_file(source)
    require(hashes["md5"] == lock["image_md5"] and hashes["sha256"] == lock["image_sha256"],
            "Kernel reference does not match the frozen HC3 artifact. No kernel was staged.")
    project.initialize()
    folder = project.work / "kernel"
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / "reference.img4"
    if destination.exists():
        require(destination.read_bytes() == source.read_bytes(), "An existing kernel reference differs.")
    else:
        shutil.copyfile(source, destination)
    raw = folder / "reference.raw"
    project.run([project.tool("img4"), "-i", destination, "-o", raw])
    require(raw.stat().st_size == lock["raw_size"] and digest_file(raw, ("sha256",))["sha256"] == lock["raw_sha256"],
            "The reference kernel payload differs from the frozen HC3 payload.")
    project.record("kernel", {"mode": "verified-local-reference", "image": str(destination),
                              "image_hashes": hashes, "raw_sha256": lock["raw_sha256"],
                              "clean_rebuild_complete": False})
    say("Exact HC3 local reference staged (development mode).", 'success')


def reference(project: Project) -> Path:
    stage = project.stage("kernel")
    lock = load_json(project.profile_path("kernel-reference.json"))
    require(bool(stage.get("image")), "Kernel is not packaged with a device ticket yet. Run capture, then rebuild the bundle.")
    path = Path(stage["image"])
    require(stage['mode'] in {'verified-local-reference', 'source-rebuilt'}, 'Unknown staged kernel mode.')
    expected = stage['image_hashes']['sha256'] if stage['mode'] == 'source-rebuilt' else lock['image_sha256']
    require(path.is_file() and digest_file(path, ("sha256",))["sha256"] == expected, "Staged kernel reference changed.")
    if stage['mode'] == 'source-rebuilt':
        import hashlib
        raw_lock = lock['raw_sha256'] if lock['raw_sha256'] is not None else (stage['raw_sha256'] if project.research else None)
        im4p_lock = lock['im4p_sha256'] if lock['im4p_sha256'] is not None else (stage.get('im4p_sha256') if project.research else None)
        require(stage.get('clean_rebuild_complete') and raw_lock and stage['raw_sha256'] == raw_lock and
                hashlib.sha256(split_image(path.read_bytes())[0]).hexdigest() == im4p_lock,
                'Source-built kernel acceptance record changed.')
    return path
