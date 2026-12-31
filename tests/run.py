# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a test module against the source tree, without the parts Meson generates."""

import sys
import types
import unittest
from pathlib import Path

root, name = Path(sys.argv[1]), sys.argv[2]

# The real bioscope/__init__.py needs an installed settings schema
package = types.ModuleType("bioscope")
package.__path__ = [str(root / "bioscope")]
sys.modules["bioscope"] = package
sys.path.insert(0, str(root / "tests"))

unittest.main(module=name, argv=[name])
