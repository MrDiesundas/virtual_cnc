"""Entry point for PyInstaller: CNC_Control.exe starts the control screen."""

import sys

from virtual_cnc.app_paths import use_data_from_command_line

use_data_from_command_line(sys.argv)

from virtual_cnc.cnc_control import main  # noqa: E402  (after --data: it reads DATA_DIR)

main()
