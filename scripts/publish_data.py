"""生成 GitHub 公共资料：python scripts/publish_data.py。生成后自行审阅、提交 public-data/。"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from apurl.online_resources import publish_resources

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=ROOT / 'data')
    parser.add_argument('--output', type=Path, default=ROOT / 'public-data')
    args = parser.parse_args()
    print(json.dumps(publish_resources(args.data, args.output), ensure_ascii=False, indent=2))
