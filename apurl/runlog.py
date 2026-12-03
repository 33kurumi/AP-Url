"""日志时间、环境摘要、逐页证据及导出。"""
import importlib.metadata
import json
import platform
import sys
import zipfile
import uuid
from datetime import datetime
from pathlib import Path


def format_line(message):
    text = str(message)
    level = 'ERROR' if any(x in text for x in ('Traceback', 'Error:', '错误：', '失败：')) else 'WARN' if any(x in text for x in ('⚠', '警告', '未完成', '暂不可用')) else 'INFO'
    stamp = datetime.now().astimezone().isoformat(timespec='milliseconds')
    return '\n'.join(f'{stamp} [{level}] {line}' for line in text.splitlines())


def environment(config=None):
    versions = {}
    for package in ['numpy', 'opencv-python', 'onnxruntime', 'rapidocr-onnxruntime', 'PySide6', 'mss', 'dxcam']:
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = 'not installed'
    keys = ['manual_interval', 'manual_diff', 'page_delay', 'switch_delay', 'max_pages', 'backend', 'capture_backend', 'full_rescan']
    return dict(python=sys.version, platform=platform.platform(), dependencies=versions,
                config={k: config[k] for k in keys if config and k in config})


def trace_page(path, category, page, meta):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    event = dict(time=datetime.now().astimezone().isoformat(timespec='milliseconds'), category=category,
                 position=meta.get('page_position'), ocr_seconds=meta.get('ocr_seconds'),
                 rows=[r.to_dict() for r in page.rows])
    with path.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + '\n')


def save_rejected_page(data_dir, uid, category, page, meta, image):
    """保存待核验原图和 OCR 证据；不是已确认训练标签，也不进入正式 records。"""
    import cv2
    root = Path(data_dir) / 'debug' / 'rejected'
    root.mkdir(parents=True, exist_ok=True)
    stem = f'{datetime.now():%Y%m%d-%H%M%S-%f}-{uuid.uuid4().hex[:8]}'
    path = root / f'{stem}.png'
    ok, encoded = cv2.imencode('.png', image)
    if not ok:
        raise OSError('无法编码拒收截图')
    path.write_bytes(encoded.tobytes())
    evidence = dict(uid=uid, category=category, position=meta.get('page_position'),
                    reason=meta.get('rejected_reason'), verified=False,
                    row_count_verified=meta.get('row_count_verified', False),
                    unplaced_rows=meta.get('unplaced_rows', []),
                    rows=[row.to_dict() for row in page.rows])
    path.with_suffix('.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
    return path


def export_logs(data_dir, destination, config=None):
    root, destination = Path(data_dir) / 'debug', Path(destination)
    files = sorted([*root.glob('session-*.log'), *root.glob('session-*.pages.jsonl')])
    if destination.suffix.lower() == '.txt':
        parts = [json.dumps(environment(config), ensure_ascii=False, indent=2)]
        parts.extend(f'\n===== {p.name} =====\n{p.read_text(encoding="utf-8")}' for p in files)
        destination.write_text('\n'.join(parts), encoding='utf-8')
    else:
        with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('environment.json', json.dumps(environment(config), ensure_ascii=False, indent=2))
            for path in files:
                archive.write(path, path.name)
    return len(files)
