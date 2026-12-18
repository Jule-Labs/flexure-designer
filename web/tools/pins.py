"""Print ``name==version`` for the browser's pure-Python wheels, as pinned in uv.lock."""

import sys
import tomllib

# Not in the Pyodide distribution; each publishes a py3-none-any wheel.
WANTED = ("python-multipart", "typing-inspection", "ezdxf", "trimesh", "meshio", "cma")


def main(lock_path: str) -> None:
    with open(lock_path, "rb") as f:
        packages = {p["name"]: p["version"] for p in tomllib.load(f)["package"]}
    for name in WANTED:
        print(f"{name}=={packages[name]}")


if __name__ == "__main__":
    main(sys.argv[1])
