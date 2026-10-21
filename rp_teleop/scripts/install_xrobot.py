"""Install a prebuilt XRobot binding into this interpreter, without path injection."""

import argparse
import importlib.util
from pathlib import Path
import shutil
import sys
import sysconfig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory containing the SDK extension and native libraries")
    args = parser.parse_args()
    source = args.directory.expanduser().resolve()
    extension = source / ("xrobotoolkit_sdk" + sysconfig.get_config_var("EXT_SUFFIX"))
    if not extension.is_file():
        parser.error(f"No binding compatible with Python {sys.version_info[:2]} at {extension}")
    destination = Path(sysconfig.get_path("platlib"))
    files = [extension, *source.glob("lib*.so*")]
    for item in files:
        target = destination / item.name
        if item != target:
            shutil.copy2(item, target)
    spec = importlib.util.find_spec("xrobotoolkit_sdk")
    if spec is None:
        raise RuntimeError("Installed SDK was not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    print(f"SDK installed: {spec.origin}")
    print(f"Native callback API: {hasattr(module, 'register_frame_callback')}")


if __name__ == "__main__":
    main()
