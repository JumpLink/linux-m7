#!/usr/bin/env python3
"""Flatten installed kernel modules for the initramfs and write a load order.

The initramfs has no depmod. Each module lists its module dependencies in the
`depends=` modinfo field, so a topological sort of those fields gives an order
that plain `insmod` can follow.
"""

import argparse
import pathlib
import re
import shutil
import sys

DEPENDS = re.compile(rb"(?:^|\0)depends=([^\0]*)\0")


def module_name(path):
    return path.name.removesuffix(".ko").replace("-", "_")


def module_depends(path):
    match = DEPENDS.search(path.read_bytes())
    if not match or not match.group(1):
        return []
    return [name.decode().replace("-", "_") for name in match.group(1).split(b",")]


def load_order(modules, roots=None):
    """Return module names, dependencies first. `modules` maps name -> path.

    With `roots`, only those modules and their dependencies are returned."""
    order = []
    state = {}

    def visit(name):
        if state.get(name) == "done":
            return
        if state.get(name) == "visiting":
            raise ValueError(f"module dependency cycle at {name}")
        state[name] = "visiting"
        for dep in module_depends(modules[name]):
            if dep not in modules:
                raise ValueError(f"{name} needs {dep}, which was not installed")
            visit(dep)
        state[name] = "done"
        order.append(name)

    for name in sorted(roots if roots else modules):
        if name not in modules:
            raise ValueError(f"requested module {name} was not installed")
        visit(name)
    return order


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("modroot", type=pathlib.Path)
    parser.add_argument("output", type=pathlib.Path)
    parser.add_argument("roots", nargs="*", help="only these modules and their dependencies")
    args = parser.parse_args(argv)

    modules = {}
    for path in sorted(args.modroot.rglob("*.ko")):
        name = module_name(path)
        if name in modules:
            raise ValueError(f"duplicate module name {name}")
        modules[name] = path
    order = load_order(modules, [r.replace('-', '_') for r in args.roots])
    args.output.mkdir(parents=True, exist_ok=True)
    for name in order:
        shutil.copyfile(modules[name], args.output / f"{name}.ko")
    (args.output / "order").write_text("".join(f"{name}\n" for name in order))
    print(f"m7-modules: {len(order)} modules")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
