"""Runs ON the camera: install Python packages from wheel files, no internet.

A wheel (.whl) is a zip file with the package already built for the camera,
so installing it means unpacking it into one folder (pylib). BART is started
with PYTHONPATH pointing there, so the camera's own Python stays untouched.

    python3 install_wheels.py /data/bart/wheels /data/bart/pylib
"""
import os
import shutil
import sys
import zipfile


def install(wheel_dir, target):
    wheels = sorted(f for f in os.listdir(wheel_dir) if f.endswith(".whl"))
    if not wheels:
        print("No wheel files found in " + wheel_dir)
        return 1
    if os.path.isdir(target):
        shutil.rmtree(target)
    os.makedirs(target)
    for name in wheels:
        with zipfile.ZipFile(os.path.join(wheel_dir, name)) as wheel:
            for member in wheel.infolist():
                path = member.filename
                parts = path.split("/")
                # <pkg>.data/purelib|platlib/... belongs in site-packages too;
                # scripts and headers are not needed by BART.
                if parts[0].endswith(".data"):
                    if len(parts) > 2 and parts[1] in ("purelib", "platlib"):
                        path = "/".join(parts[2:])
                    else:
                        continue
                if not path or path.endswith("/"):
                    continue
                destination = os.path.join(target, path)
                folder = os.path.dirname(destination)
                if not os.path.isdir(folder):
                    os.makedirs(folder)
                with wheel.open(member) as source, open(destination, "wb") as out:
                    shutil.copyfileobj(source, out)
                mode = (member.external_attr >> 16) & 0o777
                if mode:
                    os.chmod(destination, mode)
        print("installed " + name)
    print("All %d packages installed in %s" % (len(wheels), target))
    return 0


if __name__ == "__main__":
    sys.exit(install(sys.argv[1], sys.argv[2]))
