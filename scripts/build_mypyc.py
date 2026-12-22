"""Optional: compile the Petri-net search's hot modules with mypyc, in place.

    python scripts/build_mypyc.py            # build the extensions next to the sources
    python scripts/build_mypyc.py --clean    # remove them (back to pure Python)

Needs `mypy` (the dev extra) and a C compiler (MSVC Build Tools on Windows).
Python imports an extension module before the `.py` of the same name, so the
compiled modules are used whenever they are present; without them everything
runs as plain Python. Rebuild (or clean) after editing a compiled module: a
stale extension still shadows the new source, and the package warns when it
finds one older than its source.
"""

from __future__ import annotations

import argparse
import os
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PACKAGE = SRC / "deepdeck_examples" / "effect_graph"

# Hot path of the proof search (profiled on the bench positions' nets): the net
# and its marking core, the relaxed heuristic, move generation and the AND-OR search.
# A compiled class may only inherit from classes compiled with it: every layer of `AndOrSearch` is listed.
MODULES = [
    "relaxed.py", "search.py",
    # the adversarial search (`adversarial.py` re-exports it), bottom up
    "loop_steps.py", "landmarks.py", "mover.py", "holdings.py", "proof_tree.py", "search_state.py",
    "proof_table.py", "block_answers.py", "block_order.py", "damage_through.py", "children.py", "loop_acceleration.py", "proof_search.py",
    "expectimax.py", "adversarial.py",
]
GROUP = "deepdeck_effect_graph"
# compiled in a first trial build: a leftover one is removed too
EARLIER = ["petri.py"]


def _extensions() -> list[Path]:
    # only mypyc's own extensions (also one left by an older module list): another extension in
    # the package, such as the Cython net kernel, is not ours to remove
    ours = {Path(name).stem for name in [*MODULES, *EARLIER]}
    found = [p for p in PACKAGE.iterdir() if p.suffix in (".pyd", ".so") and p.name.split(".")[0] in ours]
    found += [p for p in SRC.iterdir() if p.name.startswith(GROUP + "__mypyc") and p.suffix in (".pyd", ".so")]
    return found


def clean() -> None:
    for path in _extensions():
        path.unlink()
        print("removed", path.relative_to(ROOT))


def build(build_temp: str | None) -> None:
    from mypyc.build import mypycify
    from setuptools import setup  # type: ignore[import-untyped]

    clean()
    os.chdir(SRC)  # module names come from paths relative to src
    paths = [str(Path("deepdeck_examples") / "effect_graph" / name) for name in MODULES]
    temp = build_temp or tempfile.mkdtemp(prefix="mypyc-")
    # Only the compiled modules must type-check; imported ones are analysed silently.
    extensions = mypycify(["--follow-imports=silent", *paths], opt_level="3", group_name=GROUP, target_dir=str(Path(temp) / "c"))
    setup(
        name="deepdeck-effect-graph-mypyc",
        ext_modules=extensions,
        script_args=["build_ext", "--inplace", "--build-temp", str(Path(temp) / "obj")],
    )
    shutil.rmtree(SRC / "build", ignore_errors=True)  # setuptools' copy of the extensions
    if not build_temp:
        shutil.rmtree(temp, ignore_errors=True)
    print("compiled:", ", ".join(p.name for p in _extensions()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--clean", action="store_true", help="remove the compiled modules")
    parser.add_argument("--build-temp", help="folder for generated C and objects (default: a temporary folder)")
    args = parser.parse_args()
    if args.clean:
        clean()
    else:
        build(args.build_temp)


if __name__ == "__main__":
    main()
