"""Bundles in the open bundle format (protocol whm-deployment 1.0, see docs/bundle-format.md).

Builds and locally validates a bundle from a local site or from a project's sources. Nothing here
connects to a server: uploading a bundle is up to the hosting integration that consumes it.
"""
import shutil
import tarfile
import tempfile
from pathlib import Path

from . import ids, protocol, runtime
from .errors import ValidationError


def components_scope(project):
    comps = project.components
    scope = {"core": False, "themes": sorted(comps.get("themes", [])), "plugins": sorted(comps.get("plugins", [])),
             "mu_plugins": bool(comps.get("mu_plugins"))}
    for n in scope["themes"] + scope["plugins"]:
        ids.validate_component(n)
        if not (project.path / n).is_dir():
            raise ValidationError(f"Component source {project.path / n} is missing", code="incomplete_bundle")
    if not (scope["themes"] or scope["plugins"] or scope["mu_plugins"]):
        raise ValidationError("The project declares no theme or plugin sources for a code-only deployment "
                              "(project.json components)", code="incomplete_bundle")
    return scope


def wordpress_section(facts, project):
    custom = set(project.components.get("themes", [])) | set(project.components.get("plugins", []))
    commercial = {d.get("slug") for d in project.dependencies if d.get("source") == "commercial"}
    return {"version": facts.get("wp_version") or "0", "table_prefix": facts.get("table_prefix") or "wp_",
            **({"active_theme": facts["active_theme"]} if facts.get("active_theme") and ids.COMPONENT_RE.match(
                facts["active_theme"]) else {}),
            "themes": protocol.package_entries(facts.get("themes") or [], custom, commercial)[:200],
            "plugins": protocol.package_entries(facts.get("plugins") or [], custom, commercial)[:500],
            "woocommerce": {"used": any(p.get("name") == "woocommerce" and p.get("status") == "active"
                                        for p in facts.get("plugins") or [])}}


# ---------------------------------------------------------------- bundle production

def build_bundle(root, project, mode, *, requested_domain=None, facts=None, workspace=None, out_dir=None,
                 db_upgrade=False):
    """Produce and locally validate a whm-deployment bundle. Returns (path, manifest, digest)."""
    slug = ids.validate_slug(project.slug)
    deployment_id = protocol.new_deployment_id(slug)
    out = Path(out_dir) if out_dir else Path(root) / "bundles" / f"{slug}-{deployment_id}"
    (Path(root) / "bundles").mkdir(exist_ok=True)
    (Path(root) / "bundles").chmod(0o700)
    tmp = Path(tempfile.mkdtemp(prefix=f"wpctl-{slug}-", dir=Path(root) / "bundles"))
    try:
        archive = tmp / "files.tar.gz"
        database = None
        source_url = None
        if mode == "code-only":
            if not facts:
                raise ValidationError("A test record with site facts is required for code-only deployments")
            scope = components_scope(project)
            comps = [("themes", n, project.path / n) for n in scope["themes"]] + \
                    [("plugins", n, project.path / n) for n in scope["plugins"]]
            if scope["mu_plugins"]:
                comps.append(("mu-plugins", "mu-plugins", project.path / "mu-plugins"))
            protocol.code_archive(archive, comps)
        else:
            ws = workspace or runtime.Workspace(root, php=project.php_runtime)
            facts = ws.facts(slug)
            raw = tmp / "raw.tar.gz"
            with open(raw, "xb") as f:
                ws.export_files(slug, f)
            with open(raw, "rb") as f:
                protocol.repack(f, archive)
            raw.unlink()
            database = tmp / "database.sql"
            with open(database, "xb") as f:
                ws.export_db(slug, f, portable=True)
            if not database.stat().st_size:
                raise ValidationError("Empty database export", code="incomplete_bundle")
            source_url = runtime.source_url_ok(facts["home"])
            scope = None
        reqs = project.requirements
        manifest_fields = dict(
            slug=slug, classification=project.manifest_classification, mode=mode, source_url=source_url,
            requested_domain=requested_domain, title=project.data.get("title"), code_scope=scope,
            wordpress=wordpress_section(facts, project), requirements=reqs,
            contains_personal_data=(project.data.get("deploy") or {}).get("contains_personal_data", project.private),
            db_upgrade=db_upgrade, deployment_id=deployment_id,
            staging=(project.data.get("deploy") or {}).get("staging"))
        manifest = protocol.write_bundle(out, manifest_fields=manifest_fields, archive_path=archive,
                                         database_path=database,
                                         requirements=protocol.requirements_doc(reqs, facts.get("wp_version")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    m, digest, _ = protocol.validate_bundle(out, expected_slug=slug,
                                            expected_classification=project.manifest_classification)
    return out, m, digest


def transport_file(bundle_dir, dest):
    """tar.gz of the flat bundle directory, for transfer as one file."""
    bundle_dir = Path(bundle_dir)
    with tarfile.open(dest, "w:gz") as t:
        for name in sorted(p.name for p in bundle_dir.iterdir()):
            if name not in protocol.V1_NAMES:
                raise ValidationError(f"Unexpected file in bundle: {name}")
            t.add(bundle_dir / name, arcname=name, recursive=False)
    return dest
