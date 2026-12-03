# 启动、全屏采集与工具内分析更新

## 已交付

1. 根目录 `AP-Url.exe` 已重新编译，嵌入 `launcher.manifest` 的 `requireAdministrator`。普通权限下双击由 Windows 弹出 UAC；同意后启动的 Python 子进程继承管理员权限。已经提升权限时 Windows 不重复询问。没有修改系统 UAC 设置。
2. 修复管理员误判：旧版未声明 ctypes 的 HANDLE 类型，64 位下 `GetCurrentProcess()` 的伪句柄被错误传递。实测旧 `OpenProcessToken` 返回 0、错误码 6（无效句柄）；正确类型调用返回 1、错误码 0。现在使用 pywin32 读取令牌，查询失败单独报错，不再当成普通权限。日志明确输出工具、游戏各自的权限状态。
3. 新增 DirectX Desktop Duplication 截图（DXcam 0.3.x），默认优先使用，失败回退 MSS。按 DXGI 真实显示器边界换算屏幕坐标；静态页面也读取最新缓存帧。截图对象在线程内复用，收尾释放；不可用时限频重试，避免每一帧重复初始化。
4. 手动采样默认改为 0.08 秒，界面最低可设 0.03 秒；仍需两次稳定采样，但不再等待 OCR 完成才翻页。面板定位先缩放到 960 像素宽做形态学操作，原图尺寸用于 OCR。
5. 模拟点击保留约 60 毫秒的鼠标按下状态，避免按下、抬起都发生在游戏轮询的同一帧内。没有更换为进程注入或驱动输入。
6. 新增原生 Qt「抽卡分析」页面：顶部档案汇总、最新五星头像、各池平均出金；下方切换抽卡总结、卡片模式、数据统计。总结内按五个实际卡池分类显示已垫抽数与五星进度条，最新五星在最上方。支持账号切换、刷新、空档案状态，采集完成后直接切到分析页。
7. 自动加载最近更新账号。日常分析不再打开浏览器，HTML 仅保留为数据页的可选导出。
8. 修正同一分钟跨页记录的统计顺序；各卡池平均出金按已完成的出金段计算，不把尚未出金的垫抽混入平均值。

## 文件与运行

- 启动：`AP-Url.exe`、`launcher.manifest`、`build_launcher.ps1`。
- 截图与输入：`apurl/screen.py`、`apurl/capture.py`、`apurl/session.py`、`apurl/layout.py`。
- 分析：`apurl/analysis.py`、`apurl/report.py`、`apurl/gui.py`、`apurl/store.py`。
- DXcam 已装入当前项目 `runtime/packages`，现有运行时可直接加载；源码安装的依赖也已写入 `requirements.txt` 和 `pyproject.toml`。

请完全退出旧进程再双击新的根目录 exe。进入游戏历史记录第 1 页，先只扫一个卡池，核对日志中的权限、截图通道和页码递增，再测试全部卡池。

手动模式默认两次采样的时间约为 0.16 秒，另加动画、截图和处理开销；可先尝试每页停留约 0.2～0.3 秒，以日志是否捕获画面为准。降低采样间隔不能保证抓到从未稳定显示的页面，F9 后仍需等待已有队列处理完。

## 验证

- 37 项单测通过：原有采集与解析测试、64 位句柄与查询失败处理、全屏窗口边界失败回退、按下/抬起输入、截图静止帧与负坐标显示器换算、回退、统计时间顺序、未完成出金段平均值，以及原生分析页模式、卡池、账号切换。
- 检查重新编译 exe 的 PE 清单，确认实际包含 `requireAdministrator`，不是只修改源码。
- 当前进程权限读取与独立 pywin32 令牌读取一致；新调用不再报无效句柄。
- 原生界面使用现有账号 60 条记录完成离屏渲染，验证头像、总览、卡片、统计和切池；原始记录文件未修改。
- 原图及其 2560×1600、1600×1000 缩放图均识别出正确五行和 `1/10` 页码。缩略图定位耗时约 6～9 毫秒。

## 验证边界

当前执行环境的 DirectX 和 GDI 桌面读取都被拒绝，未能取得实际桌面帧；测试使用了真实库初始化和模拟相机回归，不能据此声称已完成游戏独占全屏验收。DXGI 支持 DirectX 全屏，但特定游戏、显卡驱动、HDR、最小化或安全桌面仍可能造成抓图不可用。需要在用户正常桌面会话中运行新版 exe 复测。

UAC 弹窗没有由自动化主动触发，验证的是已生成 exe 的实际清单。用户下次双击会按 Windows 当前 UAC 策略处理。

参考：[Windows 应用清单](https://learn.microsoft.com/en-us/windows/win32/sbscs/application-manifests)、[GetCurrentProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getcurrentprocess)、[Desktop Duplication](https://learn.microsoft.com/en-us/windows-hardware/drivers/display/desktop-duplication-api)、[DXcam 官方项目](https://github.com/ra1nty/DXcam)。
