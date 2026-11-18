# Build: python -m PyInstaller --noconfirm EduLink.spec
from pathlib import Path

root = Path(SPECPATH)
a = Analysis(
    [str(root / 'desktop.py')], pathex=[str(root)],
    binaries=[], datas=[(str(root / 'web'), 'web')],
    hiddenimports=['uvicorn.loops.asyncio', 'uvicorn.protocols.http.h11_impl',
                   'uvicorn.lifespan.on', 'webview.platforms.edgechromium',
                   'webview.platforms.winforms'],
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'torch', 'tensorflow',
              'cv2', 'mediapipe', 'ultralytics', 'scipy', 'numpy', 'matplotlib',
              'IPython', 'pytest', 'notebook'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='EduLink',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=False, icon=str(root / 'installer' / 'edulink.ico'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='EduLink')
