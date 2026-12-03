# AP-Url · 蓝色星原观测档案

一款 **Windows 本地抽卡记录采集与分析工具**。通过 OCR 读取《蓝色星原：旅谣》的观测历史，保存多账号档案，提供出金统计、五星汇总、完整 PNG 长图、JSON 导入和历史备份。

不注入游戏、不读取游戏内存、不修改游戏数据，也不上传 UID、抽卡记录或日志。

## 主要功能

- **自动／手动采集**：自动模式支持切池与翻页；手动模式由用户翻页，F9 结束并处理已捕获页面。
- **五星位置保护**：页行、真实时间、文字星级、金色背景和角色资料共同校验；普通名称及三／四星纠错不会改变已确认的五星边界。
- **自动纠错与连续采集**：异常字段局部重读、与唯一历史位置校准；仍不确定时继续扫描并展示本次结果，只对缺乏证据的出金区间标记待确认，不猜抽数。
- **增量与长期历史**：按唯一结束点对齐新记录，保留游戏中已经滚出 180 天窗口的可信旧历史。
- **多账号隔离**：自动识别 UID；失败时可重试或手动输入，不再静默写入通用档案。
- **原生分析与图片导出**：查看总览、卡片和统计图，导出包含整体概览、五星汇总和五池详情的完整 PNG 长图。
- **本地数据管理**：JSON 新增导入、历史自检、写入前备份、备份恢复及 records/state 中断恢复。
- **在线更新**：从 GitHub 获取公共角色资料、头像和独立版软件更新；个人数据不参与更新包。

## 界面预览

<table>
  <tr>
    <td align="center">
      <img src="docs/images/analysis-summary.png" alt="抽卡记录分析" width="100%">
      <br>抽卡记录分析
    </td>
    <td align="center">
      <img src="docs/images/collection.png" alt="观测记录采集" width="100%">
      <br>观测记录采集
    </td>
  </tr>
</table>

## 安装与使用

### 独立版

1. 从 [GitHub Releases](https://github.com/33kurumi/AP-Url/releases) 下载最新独立版 `AP-Url-vX.Y.Z-windows-x64-时间戳.exe`。
2. 右键程序，选择「以管理员身份运行」，或者双击运行会弹出管理员许可。游戏以管理员运行时，模拟点击需要相同权限。
3. 在游戏中打开「概率说明 → 历史记录」，回到需要采集的卡池第 1 页。
4. 点击「开始自动采集」，或按 F8；手动模式由你翻页，结束后按 F9。
5. 完成后在「抽卡分析」查看结果或导出长图。

如果 UID 识别失败，程序会在点击和写入前要求重新识别、手动输入数字 UID 或取消。公共资料可在「设置 → 更新同步」中更新，无需重装程序。

> 独立版才是单个 EXE。仓库根目录的小启动器及 `runtime/` 仅用于本机开发，不能代替独立发行版。

### 源码运行

需要 Windows 10/11 64 位和 Python 3.12 64 位：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py gui
```

详细采集规则、JSON 格式、备份恢复与故障排查见 [使用文档](docs/USER_GUIDE.md)。

## 技术栈

- Python 3.12、PySide6、QFluentWidgets
- RapidOCR / ONNX Runtime、OpenCV、NumPy、Pillow
- DXcam / MSS 截图，Windows 前台与输入权限检查
- PyInstaller 独立版构建，GitHub Releases 软件与公共资源分发
- `unittest` 回归测试及 GitHub Actions Windows CI

## 数据与素材来源

- 物品名称、卡池和初始分类：项目提供的 `data/templates/mappings.json` 种子资料。
- 角色元数据与列表头像：[蓝色星原 BWIKI](https://wiki.biligame.com/ap/角色一览) 的公开 MediaWiki 内容；保留来源索引。
- 概率说明：游戏内公示及《蓝色星原：旅谣》官方公开公告；程序不反推或修改官方概率。
- 应用图标：作者制作；OCR 模型随 RapidOCR 依赖提供。
- 用户 UID、records、state、个人规则、截图、日志和备份均属于本地数据，不进入公共资料包。

## 开发与版本

- [更新记录](CHANGELOG.md)
- [开发、测试、构建与发布文档](docs/DEVELOPMENT.md)
- [JSON 导入示例](data/templates/json-import-example.json)

当前版本为 **0.1.2**，版本变更见 [更新记录](CHANGELOG.md)。

## 许可

项目代码遵循 [MIT License](LICENSE)。QFluentWidgets 使用 GPLv3，独立版分发时同时需要遵守其对应源码等许可义务；其他依赖及素材遵循各自条款。

QFluentWidgets 原项目：[zhiyiYo/PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets)。其 GPLv3 许可及对应源码义务见发布物中的第三方通知。
