"""Print ``name==version`` as pinned in uv.lock, by default for the browser's pure-Python wheels."""

import sys
import tomllib

# Not in the Pyodide distribution; each publishes a py3-none-any wheel.
WANTED = ("python-multipart", "typing-inspection", "ezdxf", "trimesh", "meshio", "cma")


def main(lock_path: str, *names: str) -> None:
    with open(lock_path, "rb") as f:
        packages = {p["name"]: p["version"] for p in tomllib.load(f)["package"]}
    for name in names or WANTED:
        print(f"{name}=={packages[name]}")


if __name__ == "__main__":
    main(*sys.argv[1:])
