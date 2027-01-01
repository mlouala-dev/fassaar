"""Run optional model dependencies in a dedicated local Python interpreter."""
import os
from pathlib import Path
import subprocess
import sys


def shortlist(device, notify):
    if device not in ("cpu", "cuda"):
        raise ValueError("Select CPU or CUDA.")
    frozen = getattr(sys, 'frozen', False)
    root = Path(__file__).resolve().parents[1]
    helper = root / 'semantic-runtime' if frozen else root
    python = os.environ.get('FASSAAR_PYTHON') or ('python' if frozen else sys.executable)
    command = [python, '-I', '-u', '-B', '-X', 'utf8', '-c',
               'import sys; sys.path.insert(0,sys.argv.pop(1)); '
               'from fassaar_engine.semantic_index import main; main()',
               str(helper), '--mode', 'index', '--lexicon', str(root / 'fassaar_engine/rsc/lexicon.sqlite'),
               '--shortlist-only', '--device', device]
    if os.getenv("FASSAAR_BGE_DIR"):
        command.extend(["--bge-dir", os.environ["FASSAAR_BGE_DIR"]])
    notify("Checking local BGE-M3 and Nemotron…")
    with subprocess.Popen(command, cwd=helper, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, encoding="utf8", errors="replace",
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as proc:
        last = ''
        for line in proc.stdout:
            last = line.strip() or last
            notify(last)
        if proc.wait():
            raise RuntimeError(f"Local semantic setup stopped. Check FASSAAR_PYTHON and models. {last}")
