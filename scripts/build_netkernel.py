"""Build the optional net kernel (`deepdeck_examples/effect_graph/_netkernel.pyx`) in place.

    python -m pip install -e ".[netkernel]"   # the pinned Cython
    python scripts/build_netkernel.py [--build-temp DIR]

Needs Cython and a C++ compiler (MSVC Build Tools on Windows). The package runs without it: the
kernel is used only when built and `DEEPDECK_NET_KERNEL=1` (see `effect_graph/netkernel.py`).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CYTHON = "3.3.2"
"""The Cython of the `netkernel` extra in pyproject.toml."""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--build-temp", default=str(ROOT / "build" / "netkernel"),
                        help="where the compiler's intermediate files go")
    parser.add_argument("--any-cython", action="store_true",
                        help="build with another Cython than the pinned one (results not checked there)")
    args = parser.parse_args()
    import Cython
    from Cython.Build import cythonize

    if Cython.__version__ != CYTHON and not args.any_cython:
        raise SystemExit(f"Cython {Cython.__version__}: the kernel is checked with Cython {CYTHON} "
                         "(pip install -e \".[netkernel]\"), or pass --any-cython")
    from setuptools import Extension, setup

    msvc = sys.platform == "win32"
    ext = Extension(
        "deepdeck_examples.effect_graph._netkernel",
        [str((ROOT / "src/deepdeck_examples/effect_graph/_netkernel.pyx").relative_to(ROOT))],
        language="c++",
        extra_compile_args=["/O2", "/std:c++17"] if msvc else ["-O3", "-std=c++17"],
    )
    import os
    import re
    os.chdir(ROOT)
    modules = cythonize([ext], build_dir=args.build_temp, quiet=True)
    # Cython 3.3 compiles `vector[i] = a if b else c` through an unbound reference temporary (a write
    # to stray memory): refuse a kernel whose C++ has one
    for source in modules[0].sources:
        if re.search(r"__Pyx_FakeReference<[^>]*> __pyx_t_\d+;", Path(source).read_text(encoding="utf-8")):
            raise SystemExit(f"{source}: an unbound reference temporary (write the assignment as a plain if/else)")
    setup(
        name="deepdeck-netkernel",
        package_dir={"": "src"},
        ext_modules=modules,
        script_args=["build_ext", "--inplace", "--build-temp", args.build_temp],
    )


if __name__ == "__main__":
    main()
