# Third-party notes

The project uses the packages declared in [pyproject.toml](pyproject.toml). The [lockfile](uv.lock) records resolved dependencies and hashes. The Python wheel ships the application, its examples and runtime helpers. Dependency packages are installed separately.

- [Gmsh](https://gmsh.info/) supplies the plate mesher. Its published terms are GPL version 2 or later with a linking exception. See the upstream license for the precise terms.
- [DEAP](https://github.com/DEAP/deap) supports the earlier evolutionary search tools and is distributed under the LGPL.
- Numerical and geometry work uses NumPy, SciPy, Shapely, scikit-image, scikit-learn, pymoo, cma, meshio, trimesh, mapbox-earcut, ezdxf and Pillow. The local web server uses FastAPI, Pydantic and Uvicorn.
- The legacy viewer references Plotly 2.27.0 from a CDN. Earlier standalone experiments reference js-yaml 4.1.0. Both script tags carry an integrity hash, which must change together with the version. The optional AI proposal backend uses the Anthropic SDK or a separately installed CLI.
- The engineering notes cite published literature. Reference books, third-party research source archives and private test data are excluded.

Review upstream terms and include applicable notices if bundling dependencies in a redistributable application.
