"""Build the optional net kernel (`deepdeck_examples/effect_graph/_netkernel.pyx`) in place.

    python -m pip install cython
    python scripts/build_netkernel.py [--build-temp DIR]

Needs Cython and a C++ compiler (MSVC Build Tools on Windows). The package runs without it: the
kernel is used only when built and `DEEPDECK_NET_KERNEL=1` (see `effect_graph/netkernel.py`).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--build-temp", default=str(ROOT / "build" / "netkernel"),
                        help="where the compiler's intermediate files go")
    args = parser.parse_args()
    from Cython.Build import cythonize
    from setuptools import Extension, setup

    msvc = sys.platform == "win32"
    ext = Extension(
        "deepdeck_examples.effect_graph._netkernel",
        [str((ROOT / "src/deepdeck_examples/effect_graph/_netkernel.pyx").relative_to(ROOT))],
        language="c++",
        extra_compile_args=["/O2", "/std:c++17"] if msvc else ["-O3", "-std=c++17"],
    )
    import os
    os.chdir(ROOT)
    setup(
        name="deepdeck-netkernel",
        package_dir={"": "src"},
        ext_modules=cythonize([ext], build_dir=args.build_temp, quiet=True),
        script_args=["build_ext", "--inplace", "--build-temp", args.build_temp],
    )


if __name__ == "__main__":
    main()
