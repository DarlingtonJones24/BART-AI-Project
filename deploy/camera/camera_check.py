"""Runs ON the camera: reports what BART needs, as one JSON line.

Used by tools/camera_deploy.ps1 (action "check" and "deploy").
Written for old Python versions too (3.6+).
"""
import json
import os
import platform
import shutil
import sys

info = {
    "python": platform.python_version(),
    "cp": "%d%d" % sys.version_info[:2],
    "pyver": "%d.%d" % sys.version_info[:2],
    "machine": platform.machine(),
    "glibc": "-".join(platform.libc_ver()),
    "user": os.environ.get("USER") or str(os.getuid()),
    "modules": {},
    "pip": False,
    "free_mb": {},
}
for name in ("depthai", "depthai_nodes", "numpy", "PIL", "cv2"):
    try:
        module = __import__(name)
        info["modules"][name] = getattr(module, "__version__", "installed")
    except Exception as error:
        info["modules"][name] = None
try:
    import pip  # noqa: F401
    info["pip"] = True
except Exception:
    pass
for path in ("/data", "/tmp"):
    try:
        info["free_mb"][path] = shutil.disk_usage(path).free // (1024 * 1024)
    except Exception:
        info["free_mb"][path] = None
print(json.dumps(info))
