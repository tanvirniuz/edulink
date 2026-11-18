"""A configured local Python vision worker, separate from the desktop bundle."""
import json
import os
from pathlib import Path
import subprocess
import sys


def runtime_config(workspace):
    file = Path(workspace) / 'camera-runtime.json'
    try:
        data = json.loads(file.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_runtime(workspace, data):
    if set(data) != {'python', 'source_root'} or any(
            not isinstance(v, str) or not v.strip() or len(v) > 2000 for v in data.values()):
        raise ValueError('Choose a Python executable and EduLink camera source folder')
    python = Path(data['python']).expanduser().resolve()
    source = Path(data['source_root']).expanduser().resolve()
    if not python.is_file() or python.name.lower() not in ('python.exe','pythonw.exe','python','python3'):
        raise ValueError('Choose the installed Python executable, not EduLink.exe')
    if not (source/'camera_worker.py').is_file() or not (source/'core'/'vision.py').is_file():
        raise ValueError('Camera source folder must contain camera_worker.py and core/vision.py')
    result = {'python':str(python), 'source_root':str(source)}
    file = Path(workspace)/'camera-runtime.json'
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2), encoding='utf-8')
    temporary.replace(file)
    return result


def enroll_command(workspace, staging, control, status, name):
    """Live enrollment window in the same external camera runtime."""
    command, source = worker_command(workspace, workspace/'data'/'unused.db', control, status)
    script = source/'enroll_worker.py'
    if not script.is_file():
        raise ValueError('The camera source folder has no enroll_worker.py. Point Camera runtime setup at the updated EduLink source folder.')
    return [command[0], str(script), '--workspace', str(Path(workspace).resolve()), '--staging', str(staging),
            '--status-file', str(status), '--control-file', str(control), '--name', name], source


def worker_command(workspace, database, control, status):
    workspace = Path(workspace).resolve()
    config = runtime_config(workspace)
    source_value = os.getenv('EDULINK_CAMERA_SOURCE') or config.get('source_root')
    python_value = os.getenv('EDULINK_CAMERA_PYTHON') or config.get('python')
    if not source_value and (workspace/'camera_worker.py').is_file():
        source_value = str(workspace)
    if not getattr(sys,'frozen',False):
        source_value = source_value or str(Path(__file__).resolve().parent.parent)
        python_value = python_value or sys.executable
    if not source_value or not python_value:
        raise ValueError('Camera setup required. In Classroom Monitoring, set the existing Python executable and EduLink source folder, then save and start camera.')
    source = Path(source_value).resolve()
    python = Path(python_value).resolve()
    if not python.is_file() or not (source/'camera_worker.py').is_file():
        raise ValueError('Configured camera runtime is missing. Update Camera runtime setup in Classroom Monitoring.')
    return [str(python), str(source/'camera_worker.py'), '--db',str(Path(database).resolve()),
            '--workspace',str(workspace), '--control-file',str(control), '--status-file',str(status)], source


def launch_worker(command, cwd, log):
    env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
    # Do not pass a frozen application's Python search paths to external Python.
    env.pop('PYTHONHOME',None)
    env.pop('PYTHONPATH',None)
    reset_dll = os.name == 'nt' and getattr(sys,'frozen',False)
    if reset_dll:
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        return subprocess.Popen(command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    finally:
        if reset_dll:
            ctypes.windll.kernel32.SetDllDirectoryW(str(sys._MEIPASS))
