"""python -m virtual_cnc starts the control screen."""

import sys

from .app_paths import use_data_from_command_line

use_data_from_command_line(sys.argv)

from .cnc_control import main  # noqa: E402  (after --data: it reads DATA_DIR)

main()
