"""nvx-vbios: what each byte of a GM107 VBIOS is, and what the stock driver does with it.   nvx-vbios STEP --help"""
import sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from vbios.cli import main
sys.exit(main())
