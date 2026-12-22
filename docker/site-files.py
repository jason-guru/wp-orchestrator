#!/usr/bin/env python3
"""Extract only regular files and directories, as the site user, into a fresh staging directory."""
import os, sys, tarfile, tempfile, shutil
from pathlib import Path, PurePosixPath

def normalize(root):
    for base, dirs, files in os.walk(root, followlinks=False):
        for d in dirs:
            p=Path(base)/d
            if p.is_symlink(): raise ValueError(f'Unexpected symlink: {p}')
            p.chmod(0o2750)
        for f in files:
            p=Path(base)/f
            if p.is_symlink() or not p.is_file(): raise ValueError(f'Unexpected special file: {p}')
            p.chmod(0o640)

def extract(stream, dest):
    total=0; count=0
    with tarfile.open(fileobj=stream, mode='r|gz') as tar:
        for m in tar:
            p=PurePosixPath(m.name)
            if p.is_absolute() or '..' in p.parts or (not m.isfile() and not m.isdir()):
                raise ValueError(f'Unsafe archive member: {m.name}')
            if p.name in ('wp-config.php','.maintenance'):
                raise ValueError(f'Forbidden archive member: {m.name}')
            count+=1; total+=m.size
            if count>100000 or total>2*1024**3: raise ValueError('Archive exceeds starter limits')
            out=dest.joinpath(*p.parts)
            if m.isdir(): out.mkdir(parents=True,exist_ok=True)
            else:
                out.parent.mkdir(parents=True,exist_ok=True)
                with tar.extractfile(m) as src, out.open('xb') as dst: shutil.copyfileobj(src,dst)

def replace_contents(stage,target):
    if target.is_symlink() or not target.is_dir(): raise ValueError('Unsafe destination')
    # Copy into setgid public tree so host nginx group is inherited; never preserve archive owners.
    for child in target.iterdir():
        if child.is_symlink() or child.is_file(): child.unlink()
        elif child.is_dir(): shutil.rmtree(child)
        else: raise ValueError(f'Unexpected file: {child}')
    for child in stage.iterdir():
        dst=target/child.name
        if child.is_dir(): shutil.copytree(child,dst,copy_function=shutil.copyfile)
        else: shutil.copyfile(child,dst)
    normalize(target)

if __name__=='__main__':
    action=sys.argv[1]; public=Path(sys.argv[2]);
    if action=='normalize': normalize(public); sys.exit(0)
    private=Path(sys.argv[3]);
    with tempfile.TemporaryDirectory(dir=private) as tmp:
        stage=Path(tmp); extract(sys.stdin.buffer,stage)
        if action=='import':
            if not (stage/'wp-settings.php').is_file(): raise ValueError('Not a WordPress root')
            replace_contents(stage,public)
        elif action in ('theme','plugin'):
            slug=sys.argv[4]
            import re
            # Third-party packages may use capitals (e.g. Divi, Avada); still one safe path component.
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}',slug) or slug.endswith('.'): raise ValueError('Invalid code slug')
            if action=='theme' and not (stage/'style.css').is_file(): raise ValueError('Missing theme style.css')
            if action=='plugin' and not any(stage.glob('*.php')): raise ValueError('Missing plugin PHP file')
            themes=public/'wp-content'/('themes' if action=='theme' else 'plugins')
            if themes.is_symlink() or themes.parent.is_symlink(): raise ValueError('Unsafe code directory')
            target=themes/slug
            if target.is_symlink(): raise ValueError('Unsafe code target')
            target.mkdir(parents=True,exist_ok=True); target.chmod(0o2750)
            replace_contents(stage,target)
        else: raise ValueError('Unknown action')
