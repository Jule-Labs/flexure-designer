"""Browser (Pyodide) runtime for Flexure Designer.

This package is installed only in the web build. It runs the unchanged FastAPI
application in a Web Worker and adapts the few places that need a native
process: gmsh meshing, subprocess solves and thread pools. The desktop install
does not import it.
"""

__all__ = ["bridge", "mesher", "patches"]
