"""Build a private Windows preview installer from a verified desktop package."""
import argparse
import hashlib
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent.parent


def nsis_quote(value):
    return str(value).replace('$', '$$').replace('"', '$\\"')


def build(payload, compiler, output):
    payload = payload.resolve()
    output = output.resolve()
    if not (payload / 'EduLink.exe').is_file():
        raise ValueError('Missing verified EduLink.exe payload')
    files = sorted(p for p in payload.rglob('*') if p.is_file())
    forbidden = {'.db', '.sqlite', '.key', '.pem', '.p12', '.wav', '.pt', '.onnx', '.task'}
    for path in files:
        relative = path.relative_to(payload).as_posix()
        public_ca = relative == '_internal/certifi/cacert.pem' and b'PRIVATE KEY' not in path.read_bytes()
        if path.name.startswith('.env') or path.name in ('camera-runtime.json','device-connections.json') or (path.suffix.lower() in forbidden and not public_ca):
            raise ValueError('Private/runtime asset in payload: '+str(path.relative_to(payload)))
    manifest = ROOT / '.build' / 'installer-uninstall-manifest.nsh'
    manifest.parent.mkdir(exist_ok=True)
    lines = ['; Exact packaged-file manifest; no recursive removal.']
    for path in files:
        lines.append('Delete "$INSTDIR\\'+nsis_quote(str(path.relative_to(payload)))+'"')
    directories = sorted((p for p in payload.rglob('*') if p.is_dir()),
                         key=lambda p: len(p.parts), reverse=True)
    for path in directories:
        lines.append('RMDir "$INSTDIR\\'+nsis_quote(str(path.relative_to(payload)))+'"')
    manifest.write_text('\n'.join(lines)+'\n', encoding='utf-8-sig')
    output.parent.mkdir(parents=True,exist_ok=True)
    subprocess.run([str(compiler.resolve()), '/V2', '/DPAYLOAD='+str(payload),
                    '/DOUTFILE='+str(output), '/DUNINSTALL_MANIFEST='+str(manifest),
                    str(ROOT/'installer'/'EduLink.nsi')], check=True, cwd=ROOT/'installer')
    digest=hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix('.exe.sha256').write_text(digest+'  '+output.name+'\n')
    print('Installer:',output)
    print('SHA256:',digest)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payload',type=Path,required=True)
    parser.add_argument('--compiler',type=Path,required=True)
    parser.add_argument('--output',type=Path,default=ROOT/'dist'/'installer'/'EduLink-Setup-0.4.0.exe')
    args=parser.parse_args()
    build(args.payload,args.compiler,args.output)
