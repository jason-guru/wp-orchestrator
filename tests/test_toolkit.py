import importlib.machinery, importlib.util, io, os, tarfile, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def load(name,path):
    loader=importlib.machinery.SourceFileLoader(name,str(path)); spec=importlib.util.spec_from_loader(name,loader); mod=importlib.util.module_from_spec(spec); loader.exec_module(mod); return mod
ctl=load('wpctl',ROOT/'wpctl')
files=load('site_files',ROOT/'docker/site-files.py')

def archive(name, data=b'hello', type_=tarfile.REGTYPE):
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode='w:gz') as t:
        info=tarfile.TarInfo(name); info.type=type_; info.size=len(data) if type_==tarfile.REGTYPE else 0; info.linkname='/etc/passwd'
        t.addfile(info,io.BytesIO(data) if type_==tarfile.REGTYPE else None)
    buf.seek(0); return buf
class ToolkitTests(unittest.TestCase):
    def test_slugs(self):
        self.assertEqual(ctl.slug_ok('fitness-2'),'fitness-2')
        for slug in ['../a','A','-a','a_b','a;id','a'*25]:
            with self.assertRaises(SystemExit): ctl.slug_ok(slug)
    def test_domains(self):
        self.assertEqual(ctl.domain_ok('fitness-demo.example.com'),'fitness-demo.example.com')
        for d in ['https://a.com','a.com:80','a.com;','a.-com','localhost']:
            with self.assertRaises(SystemExit): ctl.domain_ok(d)
    def test_generated_nginx(self):
        config=ctl.nginx_config('fitness','fitness.localhost',False)
        for fragment in ['server_name fitness.localhost;', 'fastcgi_pass unix:/srv/wp/run/fitness.sock;', 'SCRIPT_FILENAME /srv/wp/sites/fitness/public', 'wp-config', 'maintenance', 'xmlrpc.php']:
            self.assertIn(fragment,config)
    def test_safe_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); files.extract(archive('wp-content/theme.css'),root)
            self.assertEqual((root/'wp-content/theme.css').read_bytes(),b'hello')
    def test_bad_archives(self):
        for name,typ in [('../escape',tarfile.REGTYPE),('/etc/passwd',tarfile.REGTYPE),('wp-config.php',tarfile.REGTYPE),('sub/wp-config.php',tarfile.REGTYPE),('link',tarfile.SYMTYPE),('link',tarfile.LNKTYPE)]:
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaises(ValueError): files.extract(archive(name,type_=typ),Path(d))
    def test_replace(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); stage=root/'stage'; target=root/'target'; stage.mkdir();target.mkdir(); (stage/'new.php').write_text('new'); (target/'old.php').write_text('old')
            files.replace_contents(stage,target);self.assertFalse((target/'old.php').exists());self.assertEqual((target/'new.php').read_text(),'new');self.assertEqual((target/'new.php').stat().st_mode&0o777,0o640)
    def test_import_does_not_change_process_state(self):
        cwd=Path.cwd(); before=os.umask(0o022); os.umask(before)
        load('wpctl_again',ROOT/'wpctl')
        self.assertEqual(Path.cwd(),cwd)
        after=os.umask(before); self.assertEqual(after,before)
    def test_source_urls(self):
        self.assertEqual(ctl.source_url_ok('http://fitness.localhost:8088'),'http://fitness.localhost:8088')
        self.assertEqual(ctl.source_url_ok('https://fitness-demo.example.com/'),'https://fitness-demo.example.com')
        for u in [None,'','http://','https://','ftp://a.com','http://a.com/sub','http://a.com?x=1','http://a.com#f','http://u:p@a.com','http://a .com',' http://a.com']:
            with self.assertRaises(SystemExit): ctl.source_url_ok(u)
    def test_code_archive_skips_node_modules_and_dotdirs(self):
        with tempfile.TemporaryDirectory() as d:
            theme=Path(d)/'ironpeak'; (theme/'node_modules/.bin').mkdir(parents=True); (theme/'.git').mkdir()
            (theme/'style.css').write_text('/* Theme Name: x */'); (theme/'node_modules/.bin/tool').symlink_to('/bin/sh'); (theme/'.git/HEAD').symlink_to('/etc/passwd')
            buf=io.BytesIO(); ctl.code_archive(theme,buf); buf.seek(0)
            with tarfile.open(fileobj=buf,mode='r:gz') as t: self.assertEqual(t.getnames(),['style.css'])
    def test_code_archive_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as d:
            theme=Path(d)/'ironpeak'; theme.mkdir(); (theme/'style.css').write_text(''); (theme/'evil.php').symlink_to('/etc/passwd')
            with self.assertRaises(SystemExit): ctl.code_archive(theme,io.BytesIO())
    def test_nginx_denies_sample_configs(self):
        import re
        config=ctl.nginx_config('fitness','fitness.localhost',False)
        pattern=re.search(r'location ~\* (/\(\?:wp-config\S+) \{ deny all; \}',config).group(1)
        for p in ['/wp-config.php','/wp-config-docker.php','/WP-CONFIG-SAMPLE.PHP']:
            self.assertTrue(re.search(pattern,p,re.I),p)
        self.assertFalse(re.search(pattern,'/wp-login.php',re.I))
if __name__=='__main__': unittest.main()
