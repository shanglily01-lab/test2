from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.paper_roll import *  # re-export strategy for offline validation

if __name__ == '__main__':
    if sys.argv[1:] != ['status']:
        raise SystemExit('Usage: python scripts/paper_roll.py status')
    print(json.dumps(dashboard(), ensure_ascii=False, indent=2))
