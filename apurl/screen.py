"""线程内复用截图资源；DirectX 全屏与普通桌面截图共用物理屏幕坐标。"""
from __future__ import annotations

import re
import threading
import time

import numpy as np

_local = threading.local()


class ScreenCapture:
    def __init__(self, backend="auto", log=None):
        self.backend = backend
        self.log = log or (lambda _: None)
        self.desktop = None
        self.cameras = {}
        self.warned = False
        self.started = False
        self.retry_at = 0.0

    def _mss(self, region):
        import mss

        if self.desktop is None:
            self.desktop = mss.mss()
        if region is None:
            mon = self.desktop.monitors[1]
            region = (mon["left"], mon["top"], mon["width"], mon["height"])
        x, y, w, h = map(int, region)
        return np.asarray(self.desktop.grab(dict(left=x, top=y, width=w, height=h)))[:, :, :3].copy()

    def _dxgi(self, region):
        import dxcam

        # 输出的序号与 Windows 显示器序号不保证一致，使用 DXGI 的真实桌面边界。
        outputs = re.findall(r"Device\[(\d+)\] Output\[(\d+)\]", dxcam.output_info())
        for device, output in outputs:
            key = (int(device), int(output))
            if key not in self.cameras:
                self.cameras[key] = dxcam.create(device_idx=key[0], output_idx=key[1], output_color="BGR")
            camera = self.cameras[key]
            bounds = camera._output.desc.DesktopCoordinates
            left, top, right, bottom = bounds.left, bounds.top, bounds.right, bounds.bottom
            x, y, w, h = region or (left, top, right - left, bottom - top)
            if not (left <= x and top <= y and x + w <= right and y + h <= bottom):
                continue
            local = (int(x - left), int(y - top), int(x + w - left), int(y + h - top))
            # 静止页面也必须返回最近帧，否则稳定检测会永远等不到第二张。
            for _ in range(3):
                frame = camera.grab(region=local, new_frame_only=False)
                if frame is not None:
                    return frame.copy()
                time.sleep(.01)
        raise RuntimeError("DirectX 暂未取得游戏所在显示器的画面")

    def grab(self, region=None):
        if self.backend == "mss" or time.monotonic() < self.retry_at:
            return self._mss(region)
        try:
            frame = self._dxgi(region)
            if not frame.size or float(frame.mean()) < 1:
                raise RuntimeError("DirectX 当前返回黑帧")
            if not self.started:
                self.log("截图通道：DirectX Desktop Duplication（支持全屏）")
                self.started = True
            return frame
        except Exception as exc:
            self.retry_at = time.monotonic() + 2
            if not self.warned:
                self.log(f"DirectX 截图暂不可用，尝试桌面截图：{exc}")
                self.warned = True
            return self._mss(region)

    def close(self):
        for camera in self.cameras.values():
            try:
                camera.release()
            except Exception:
                pass
        self.cameras.clear()
        if self.desktop is not None:
            self.desktop.close()
            self.desktop = None


def configure_capture(backend="auto", log=None):
    close_capture()
    _local.capture = ScreenCapture(backend, log)


def close_capture():
    capture = getattr(_local, "capture", None)
    if capture is not None:
        capture.close()
        del _local.capture


def grab(region=None):
    if not hasattr(_local, "capture"):
        configure_capture()
    return _local.capture.grab(region)
