"""Runs ON the camera: check that BART's packages load (started via bart.sh verify)."""
import sys
problems = []
for name in ("depthai", "depthai_nodes", "numpy", "PIL"):
    try:
        module = __import__(name)
        print("%-14s %s" % (name, getattr(module, "__version__", "ok")))
    except Exception as error:
        problems.append(name)
        print("%-14s FAILED: %s" % (name, error))
try:
    sys.path.insert(0, "src")
    import product_catalog, get_label, fill_label  # noqa: F401
    print("BART modules   ok")
except Exception as error:
    problems.append("BART modules")
    print("BART modules   FAILED: %s" % error)
print("VERIFY_OK" if not problems else "VERIFY_FAILED: " + ", ".join(problems))
