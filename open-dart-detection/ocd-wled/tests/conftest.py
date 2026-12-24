import pathlib
import sys
# Package root (ocd-wled/) so `import ocd_wled` works; tests/ is already on the path.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
