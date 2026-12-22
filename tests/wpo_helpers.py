"""Shared test fixtures. All names, domains and data are fictional."""
import importlib.machinery
import importlib.util
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SAMPLE_SQL = """-- fictional dump
/*!40101 SET NAMES utf8mb4 */;
DROP TABLE IF EXISTS `wp_options`;
CREATE TABLE `wp_options` (`option_id` bigint unsigned NOT NULL AUTO_INCREMENT, `option_name` varchar(191) NOT NULL DEFAULT '', `option_value` longtext NOT NULL, PRIMARY KEY (`option_id`)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
INSERT INTO `wp_options` VALUES (1,'siteurl','http://lumen-cafe.localhost:8088');
CREATE TABLE `wp_posts` (`ID` bigint unsigned NOT NULL, PRIMARY KEY (`ID`));
INSERT INTO `wp_posts` VALUES (1);
"""

FACTS = {"wp_version": "6.9", "table_prefix": "wp_", "home": "http://lumen-cafe.localhost:8088",
         "active_theme": "lumen",
         "themes": [{"name": "lumen", "status": "active", "version": "1.0.0"},
                    {"name": "twentytwentyfive", "status": "inactive", "version": "1.3"}],
         "plugins": [{"name": "lumen-tools", "status": "active", "version": "0.2.0"},
                     {"name": "woocommerce", "status": "active", "version": "10.4.0"}]}


def load_script(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def make_project(root, slug="lumen-cafe", classification="portfolio", theme="lumen", plugin="lumen-tools", meta=True):
    from orchestrator import projects
    root = Path(root)
    ws = root / projects.WORKSPACES[classification] / slug
    (ws / theme).mkdir(parents=True)
    (ws / theme / "style.css").write_text("/*\nTheme Name: Lumen (fictional)\nVersion: 1.0.0\nRequires PHP: 8.2\n*/\n")
    (ws / theme / "index.php").write_text("<?php echo 'lumen';\n")
    (ws / theme / "theme.json").write_text("{}\n")
    (ws / plugin).mkdir()
    (ws / plugin / f"{plugin}.php").write_text("<?php\n/*\n * Plugin Name: Lumen Tools (fictional)\n */\n")
    if meta:
        data = {"schema": 1, "slug": slug, "classification": classification, "title": "Lumen Cafe (fictional)",
                "local": {"php": "8.5"}, "requirements": {"php": ">=8.2", "mysql": ">=8.0", "php_extensions": ["mysqli"]},
                "components": {"themes": [theme], "plugins": [plugin], "mu_plugins": False},
                "dependencies": [], "builder": None, "deploy": {"contains_personal_data": classification == "private"}}
        (ws / "project.json").write_text(json.dumps(data))
    return ws


def wordpress_tar(entries=None, version="6.9"):
    """gzip tar stream shaped like the container's `export-files` (./ prefix)."""
    files = entries or {
        "./index.php": b"<?php require __DIR__ . '/wp-blog-header.php';\n",
        "./wp-config.php": b"<?php // must never be exported\n",
        "./wp-includes/version.php": f"<?php\n$wp_version = '{version}';\n".encode(),
        "./wp-admin/index.php": b"<?php\n",
        "./wp-content/themes/lumen/style.css": b"/* Theme Name: Lumen */\n",
        "./wp-content/plugins/lumen-tools/lumen-tools.php": b"<?php /* Plugin Name: Lumen Tools */\n",
        "./wp-content/uploads/2026/12/menu.txt": b"fictional upload\n",
        "./wp-content/cache/page.html": b"cached\n",
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        d = tarfile.TarInfo("./")
        d.type = tarfile.DIRTYPE
        t.addfile(d)
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class FakeWorkspace:
    """Stands in for runtime.Workspace (no Docker)."""

    def __init__(self, facts=FACTS, tar_bytes=None, sql=SAMPLE_SQL):
        self._facts = facts
        self.tar_bytes = tar_bytes or wordpress_tar()
        self.sql = sql
        self.php = "8.5"

    def facts(self, slug):
        return dict(self._facts)

    def export_files(self, slug, f):
        f.write(self.tar_bytes)

    def export_db(self, slug, f, portable=False):
        assert portable
        f.write(self.sql.encode())


class Completed:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def git_init(root):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (Path(root) / ".gitignore").write_text((ROOT / ".gitignore").read_text())
