"""`python -m jinx_observe [file]`: the report of one metrics file (scripts/doctor.sh runs this)."""
import sys

from jinx_observe import main

raise SystemExit(main(sys.argv[1:]))
