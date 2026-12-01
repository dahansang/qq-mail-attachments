"""Build the Windows V4 executable; requires requirements-build.txt."""
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
if sys.platform != 'win32':
    raise SystemExit('Build the Windows executable on Windows.')
subprocess.run([sys.executable, str(root / 'scripts' / 'check.py')], check=True)
subprocess.run([
    sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
    '--name', 'QQMailAttachments-v4', '--distpath', str(root / 'dist'),
    '--workpath', str(root / 'build'), '--specpath', str(root / 'build'),
    str(root / 'desktop' / 'qq_mail_zip.py'),
], cwd=root, check=True)
