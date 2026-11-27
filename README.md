# AP-Url · 蓝色星原 观测记录采集器

从《蓝色星原：旅谣》的 **观测记录** 界面读屏采集抽卡记录，增量合并成本地 JSON，并生成抽卡分析页。

**不注入进程、不修改内存、不劫持网络流量。** 只做两件事：截屏 + 模拟鼠标点击（点击可以关掉，只用截图模式）。

## 为什么是读屏

先把不可行的路走完，再解释为什么只剩这一条：

| 方案 | 结论 |
|---|---|
| 读本地日志 | **不落地**。游戏是 Unity + IL2CPP，`GachaManager:OnReceiveGacha` 只打调用栈不带数据；`PersistentDataPath/Log/MJLog_*.log` 里没有任何抽卡实体 |
| 抓包解密 | **自研协议**。`Lens.Framework.Managers.KcpSocket` + gate v3（ECDH 临时密钥 → HKDF 分方向派生 → AES-GCM），要拿到明文必须做双向中间人 |
| 注入 hook | 技术上可行，但游戏带 ACE 反作弊，注入属于明确的高危行为 |
| 读存档 | 记录由服务器按需下发，存档里没有 |
| **读屏 OCR** | **本方案**。零注入、零流量改动，代价是慢（3~4 s/页） |

类似工具（蓝色星原的小助手）走的是第二条路——在游戏自有 gate 协议上做中间人，登录后自己构造「查历史」请求，再把结果上传到第三方站点换分享链接。这套做法需要信任它的驱动与证书，本仓库不采用。

## 它到底怎么工作

游戏把抽卡历史渲染成一张表，**4 列 × 5 行 / 页**，左下角有页码 `N/M`，两侧是翻页箭头：

```
类型 | 名称          | 卡池名称 | 抽卡时间
灵子 | 焰境之灵(3星) | 桃笺为契 | 2026-11-27 12:22
角色 | 枫糖(4星)     | 桃笺为契 | 2026-11-27 12:22
角色 | 法兰塔(5星)   | 始源观测 | 2026-11-27 01:48   ← 整行金黄底
```

采集流程：

1. 截屏，用「高亮度 + 低饱和的大连通域」找弹窗面板 —— 不写死像素，分辨率自适应；
2. 对面板跑 PP-OCR，拿到所有文本块及坐标；
3. 用**表头文字**（类型 / 名称 / 卡池名称 / 抽卡时间）反推四个列中心 —— 这张表没有竖线，靠投影找边框不可行；
4. 按 y 坐标聚类成行，每行拆成 4 个字段；
5. 归一化：全角括号转半角、`2026-11-2712:22` 补空格、`(N星)` 抽出来当星级；
6. 5 星行做**颜色二次校验**（金黄底），文本和颜色对不上时以颜色为准；
7. 卡池名与道具名走**有限集合纠错**（词典只有 103 个道具 + 5 个池，实测 `桃笔为契` → `桃笺为契` 这类错误可以机械修掉）；
8. 分类**不读左侧菜单**，直接从「卡池名称」反推——分类与池是 1:1，比读高亮状态稳；
9. 点右箭头翻页，直到命中已有记录或箭头置灰；
10. 切下一个分类，重复；最后按序列对齐合并进 `data/records.json`。

## 识别引擎：为什么是 PP-OCR

实测对比（同一批截图）：

| 引擎 | 结果 |
|---|---|
| ddddocr | **不可用**。`岚境之灵(3星)` → `岗境之灵门星`；表头四列串成 `举名称地称抽间` |
| **PP-OCRv4（RapidOCR）** | **可用**。表头、名称、分类、UID 全对，残留只有卡池名个别字错，靠词典收回 |

同类项目用的都是 PP-OCR 家族，这也是选它的原因：

| 项目 | 识别方案 |
|---|---|
| MAA | `fastdeploy_ppocr_maa.dll` + `resource/PaddleOCR/{det,rec}/inference.onnx` |
| ALAS | `cnocr`（`module/ocr/al_ocr.py` 的 `AlOcr(CnOcr)`，mxnet 老方案） |
| BAAH | `pponnxcr`（PP-OCR 的 onnx 移植） |
| okww / oknte | `ok/task/TaskExecutor.py` 支持四后端 `paddleocr / dgocr / onnxocr / rapidocr`，全是 PP-OCR 变体 |
| 星铁小助手 | `PaddleOCR-json.exe` 子进程 |

本仓库选 **RapidOCR**（`rapidocr_onnxruntime`）：只依赖 onnxruntime，模型随包自带，pip 装得上，跨平台。不用原始 `paddleocr`，因为它拖 500MB 的 paddlepaddle。

## 安装

```bash
pip install -r requirements.txt      # 核心（OCR / 截屏 / 点击）
pip install -r requirements-gui.txt  # 图形界面（可选，不跑界面可以不装）
```

建议 Python 3.10+。OCR 模型随包自带，不需要额外下载。

Windows 上如果 `python` 指向的不是你常用的解释器，装的时候和跑的时候都写绝对路径，例如：

```powershell
& "C:\Users\<you>\AppData\Local\Programs\Python\Python312\python.exe" -m pip install -r requirements.txt
```

## 界面技术

界面上和本机那些自动化脚本对齐，用的是 **PySide6 + QFluentWidgets**（带无边框窗口 / Mica / 深色主题），不是 tkinter。

同机其它工具实际用的技术，供对照：

| 工具 | 界面技术 |
|---|---|
| ok-ww / ok-nte / BAAH | **PySide6 + QFluentWidgets + qframelesswindow**（OK-script 体系，`src/ui/*.py` 里清一色 `from qfluentwidgets import ...`） |
| MAA | C++ / Qt6 原生 |
| Auto-MAS | Electron 壳（`AUTO-MAS.exe` + `resources.pak` + `ffmpeg.dll`）+ Python 后端 |
| ALAS | 本地 Web 服务 + 浏览器（Flask 风格，`alas.py` 起 HTTP 再打开页面） |
| March7th | PyQt5 |

选 PySide6 是为了直接复用 Fluent 那套控件（SegmentedWidget / SettingCard / InfoBar），写出来的东西和 ok-ww 是同一个观感，而且用户环境里通常已经装了。

## 使用

### 图形界面（推荐）

```bash
python run.py          # 不带参数直接开界面
python run.py gui      # 等价写法
```

窗口左侧两个页面：**采集** 和 **数据**。在采集页选「自动切页」或「手动切页」，勾上要扫的卡池，点开始：

| 操作 | 说明 |
|---|---|
| **自动切页** | 点开始后工具窗口自动隐藏，把游戏切到前台，脚本自己点左侧分类、点右箭头翻页，扫完自动回到工具窗口 |
| **手动切页** | 点开始后你自己在游戏里翻页 / 切分类，工具每 0.9 s 截一次屏，画面变了才识别一次；翻完按 F9 |
| `F8` | 开始 / 结束 |
| `F9` | 中止并收尾（已采到的数据照样入库） |

采完窗口会自动弹回前台，并顺手把分析页生成为 `data/report.html`，点「打开分析页」直接看。

**关于全屏**：窗口切换用的是 `SetForegroundWindow` + `AttachThreadInput` 兜底，能自己把游戏提到前台，不需要你手动 Alt+Tab，也不需要同时开着两个窗口。

但**独占全屏（Exclusive Fullscreen）抓不到画面** —— mss 截出来是全黑，GUI 开跑时会先自检一帧，发现全黑就直接停下来提示你。把游戏显示模式改成「窗口化」或「无边框全屏」即可，无边框全屏体验和全屏几乎一样。

### 命令行

```bash
# 或者装成命令
pip install -e .
apurl gui

# 全自动采集（会接管鼠标）
python run.py capture

# 只截图不点击、不写文件（先验证面板识别对不对）
python run.py capture --dry-run --debug shots

# 只扫某几个分类
python run.py capture --pool 弦定观测 新手观测

# 离线解析已有截图（调参、复现问题用）
python run.py parse shots\*.png --out out.json

# 生成分析页 / 看导入进度
python run.py report
python run.py state
```

运行前把游戏窗口打开、停在「观测记录」界面（`概率说明 → 历史记录`）。

### 打包成 exe（可选）

```bash
pip install pyinstaller
pyinstaller -F -w -n AP-Url --add-data "data/mappings.json;data" --add-data "apurl/templates/report.html;apurl/templates" run.py
```

`rapidocr_onnxruntime` 的 onnx 模型在包目录里，PyInstaller 会自动收；如果打包后提示找不到模型，加 `--collect-data rapidocr_onnxruntime`。Qt 版界面打包时建议去掉 `-F`（单文件启动慢），并在 spec 里加 `--collect-data qfluentwidgets`。


## 增量导入与防重合

第一次是全量，之后每次只翻到「上次记到的那一条」为止。

**去重不能用时间**：一次十连的 5 条记录时间戳完全相同（`12:22` / `01:48`），时间做不了边界，也做不了 key。所以用**计数配额**：

```
fingerprint = 时间 | 类型 | 名称 | 星级      ← 同一分钟同名同星会完全撞车
旧数据里某个 fingerprint 有 n 条  →  这次最多放行「超出 n」的部分
```

这样做的好处是用户来回翻页、主手动模式反复抓同一页，都不会产生重复记录；也不需要依赖「记录时间」做边界（游戏有 1 小时延迟，最新记录时间不等于导入时刻）。

GUI 在内存里还有一层同样逻辑的 `_absorb`（`Session.acc` 记录已收次数），保证同一页被抓两遍只算一遍。

停止条件（三个，任一命中即结束该池）：

1. 某一页的行指纹与已有记录头部重合（遍历到旧数据了）；
2. 点右箭头后画面没变化（已经到最后一页）；
3. 右箭头置灰。

`state.json` 记录：

| 字段 | 含义 |
|---|---|
| `last_import_at` | 导入那一刻的时间（**不是**最新记录时间，避免延迟造成漏采） |
| `pools.<分类>.last_record_time` | 该池最新一条的记录时间 |
| `pools.<分类>.full_scan` | 这次是否扫到了最后一页 |
| `uid` | 屏幕左下角 `UID:xxxxx`，多账号自动分文件 |

## 配置

```bash
copy config.example.yaml config.local.yaml
```

`config.local.yaml` 已被 gitignore。可调项：等待时长、最多翻页数、窗口标题关键词、调试图输出目录，以及面板内各按钮的相对坐标（默认值来自 2560×1600 实测，全部是比例，换分辨率不用改）。

## 导出格式

`data/records.json`：

```json
{
  "schema": "lsxy-gacha-ocr",
  "schema_version": 1,
  "uid": "14708579493",
  "exported_at": "2026-11-27T20:00:00+08:00",
  "records": [
    {
      "pool_category": "弦定观测",
      "time": "2026-11-27 12:22",
      "name": "枫糖",
      "type": "角色",
      "stars": 4,
      "pool_name": "桃笺为契",
      "page": 1,
      "row": 3,
      "suspect": false
    }
  ]
}
```

`suspect: true` 表示这条 OCR 有疑问（名称不在词典、时间没解析出来），建议人工复核。

## 已知限制

- 记录只保留**最近 6 个月**，超期滚出窗口；超过 6 个月没导入时会退化成全量扫描（不影响已有数据）；
- 最近 **1 小时**的抽卡还不会出现在列表里（游戏侧延迟），属正常现象；
- 需要游戏在前台、UI 未被遮挡；分辨率改变不需要改配置，但**窗口被大幅缩放**时表头可能识别不到，此时会退回兜底列比例；
- 模拟点击属于 UI 自动化，是否被反作弊判定由游戏方决定，**自担风险**；`--dry-run` 模式下完全不点击。

## 目录

```
apurl/
  models.py    数据类：Record / Page / 五个分类
  dicts.py     卡池·分类·道具词典 + 有限集合纠错
  layout.py    面板检测 / 表头反推列中心 / 行聚类
  ocr.py       PP-OCR 封装（懒加载）
  parser.py    归一化 / 星级判定 / 单页解析 / UID 识别
  store.py     计数配额去重 / state / 导出
  capture.py   窗口定位 / 截屏 / 点击 / 前台切换（含 DPI 感知）
  walker.py    翻页与切池状态机
  session.py   采集流程（自动/手动两种模式，与 UI 无关）
  report.py    统计 + 分析页渲染
  gui.py       PySide6 + QFluentWidgets 界面
  cli.py       命令行入口
  templates/report.html   分析页模板
data/
  mappings.json   卡池 / 分类 / 道具 种子词典
  learned_names.json  运行时学习到的新名字（可选）
  records.json    抽卡记录
  state.json      导入进度
  report.html     分析页（运行时生成）
run.py            免安装入口
requirements.txt      核心依赖
requirements-gui.txt  界面依赖
```

## 免责

仅供查询**自己的**抽卡记录。数据只存本地，不上传任何服务器。模拟点击的风险自担。请遵守游戏用户协议。
