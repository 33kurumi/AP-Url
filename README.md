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
pip install -r requirements.txt
```

建议 Python 3.10+。OCR 模型随包自带，不需要额外下载。界面依赖（PySide6 + QFluentWidgets）也在里面 —— 这就是个 GUI 工具，不需要拆成两份。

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

窗口左侧包含**抽卡分析**、**采集**和**数据**。在采集页选「自动切页」或「手动切页」，勾上要扫的卡池，点开始：

| 操作 | 说明 |
|---|---|
| **自动切页** | 点开始后工具窗口沉到底层，把游戏切到前台，脚本自己点左侧分类、点右箭头翻页，扫完自动回到工具窗口 |
| **手动切页** | 点开始后自己翻页 / 切分类，默认每 0.08 s 抓屏，**稳定画面才送去识别**；翻完按 F9 |
| `F8` | 开始 / 结束 |
| `F9` | 中止并收尾（已采到的数据照样入库） |

手动模式的抓图和 OCR 是两个线程：按设置的间隔抓图，连续两帧稳定后才排队。默认采样窗口约 0.16 秒，另加截图处理和动画开销；通常可先按每页约 0.2～0.3 秒尝试，不必等 OCR 完成再翻页。截图资源持续复用，面板在缩略图上定位以降低采样开销。

已捕获的稳定画面暂存为临时图片，不再受 8 帧队列限制。日志显示待识别页数；按 F9 后停止抓图并处理完队列，完成后清理临时图片。降低抓图间隔只能提高采样频率，不能加快 OCR。

自动模式要求工具与游戏具备匹配的输入权限。如果游戏以管理员权限运行，请退出工具，再右键 `AP-Url.exe` 选择「以管理员身份运行」。权限不匹配时会明确报错。切分类后会核对卡池名称；点击无效会报告未完成，不会把它当成已到末页。

识别只处理表格和页码，跳过菜单、长说明和文字方向分类。底部页码优先用于判断是否到末页，并用于区分不同页上同名、同分钟的真实重复记录。

采完窗口自动回来并切到工具内「抽卡分析」。页面包含档案汇总、五星头像、按卡池的出金进度条、卡片模式和数据统计；最新记录在最上面。重新打开工具会优先加载最近更新的账号，也可用页面右上角切换账号。`数据 → 导出 HTML` 仅用于另存副本，不需要浏览器查看日常分析。

窗口会记住关闭时的大小、位置与最大化状态。采集时保持置底，不再最小化；可按 F9，或使用采集页／托盘的「恢复正常」结束采集并解除置底，已捕获的页面继续处理保存。

总体平均出金排除新手池；每个卡池自身的统计仍单独显示。出金分布柱和期望线也排除新手池，统一九档参考概率为 `(1.3,1.2,1.1,1.0,0.9,0.8,2.2,4.0,1.5)/14`，每档期望个数为该概率乘当前五星样本数。

**关于全屏**：窗口切换用的是 `SetForegroundWindow` + `AttachThreadInput` 兜底，能自己把游戏提到前台，不需要你手动 Alt+Tab，也不需要同时开着两个窗口。

截图优先使用 DXGI Desktop Duplication（DXcam），支持 DirectX 全屏画面；不可用时自动回退 MSS 桌面截图。不再要求关闭全屏。不同显卡驱动、HDR 和游戏显示模式仍可能影响抓图效果，黑帧时会先重试，再明确提示失败；无边框全屏仍可作为兼容选项。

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

### 双击启动（AP-Url.exe）

项目根目录的 `AP-Url.exe` 是个 **200 KB 的启动器**。它做的事就是替你敲一遍 `pythonw run.py`，但**跑起来的进程名也叫 `AP-Url.exe`**，不是任务管理器里那个 `pythonw.exe`：

启动器已嵌入 `requireAdministrator` 清单。普通权限下双击会弹出 Windows UAC 授权框，确认后启动管理员进程；已经提升权限时 Windows 不重复询问。拒绝授权则不启动，不会关闭 UAC 或绕过授权。

- 启动器本身：C# 编译的壳，无控制台，找不到东西会弹窗
- `runtime\AP-Url.exe`：**`pythonw.exe` 的本体副本改了名**（99 KB → 换了图标资源后 287 KB）。进程名 = 映像文件名，只有换名字这一个办法
- `runtime\` 同时带上 `python312.dll`（6.6 MB）、`python3.dll`、`vcruntime140*.dll`，整个目录 **7.1 MB**。这样 exe 的导入表由同目录直接命中，**不依赖系统 PATH、不依赖 Python 装在哪儿**，把项目整个搬到另一台装了同样 Python 的机器上也能跑
- 找解释器的顺序：`runtime\AP-Url.exe` → `APURL_PYTHON` → `python.txt` → `.venv\Scripts\pythonw.exe` → `%LOCALAPPDATA%\Programs\Python\Python3xx\` → `PATH`。`runtime\` 不在时自动退化成用系统 `pythonw.exe`（进程名就变回去了）
- 必须和 `run.py` 同一层

> 走过的弯路记一下：用 `python -m venv` 做 `runtime\AP-Url.exe` 是不行的 —— 3.12 起 venv 里的 `python.exe` 是**重定向器**，它会再拉起真正的 `pythonw.exe`，任务管理器里照样是 pythonw。必须是解释器**本体副本**。

`runtime\` 是本机生成的，不进仓库。换机器 / 升级 Python 后重建：

```powershell
.\make_runtime.ps1      # 探测已装 Python，复制副本 + dll + 生成 _pth + 打图标
.\build_launcher.ps1    # 重编启动器（换图标才需要）
```

`_pth` 里带 `win32`、`win32\lib`、`Pythonwin` 三条，是因为 `_pth` 走的是隔离模式，`pywin32.pth` 不会自动执行；`run.py` 顶部那句 `import pywin32_bootstrap` 也是为这个补的，删了 `import win32api` 就会报错。

> **为什么这 6.6 MB 省不掉**：`python312.dll` 是 CPython 的解释器本体（词法、字节码编译、求值循环、GC、内建 C 模块全在里面），exe 的导入表直接指向它，没有精简版可换。区别只在于「从项目目录加载」还是「从系统 Python 目录加载」——后者要**单机自用**才行，本仓库为了不绑 PATH / 不绑安装位置，选择了自带。对比本机同类工具：ALAS 带 `python37.dll` 3.58 MB（toolkit 共 1147 MB）、Auto-MAS 带 `python312.dll` 6.65 MB（共 448 MB）、March7th 用 PyInstaller 把它压进 14 MB 的 exe 里。想做到 MAA 那样 0.34 MB，只能不用 Python。

源码是 `launcher.cs`。图标取 `assets\icon.ico`，exe 体积随图标大小在 130~210 KB 之间浮动。

**换图标**：csc 只认「多尺寸 ico，且含 16/32/48 这些小尺寸 BMP 条目」。网上转换器、或 `Icon.save(sizes=[(256,256)])` 这种只有 256 一张的 ico，会直接编译失败。所以先把方图裁好，再用一行 PIL 打包：

```powershell
python -c "from PIL import Image; Image.open('your.png').convert('RGBA').resize((256,256)).save('assets/icon.ico', sizes=[(256,256),(128,128),(64,64),(48,48),(32,32),(16,16)])"
.\build_launcher.ps1
```

现用图标是从游戏立绘裁出来的头部特写（原图取了中间 72% 的方形）。`assets\备用.ico` 是更早那版紫色星图，留着当备份。

#### 图标到底会被谁显示（为什么以前是 Python 的）

同一个软件图标在三个地方来自三个不同源头，改一处不会连带另两处：

| 显示位置 | 数据来源 | 本项目怎么处理 |
|---|---|---|
| 任务管理器「应用 / 进程」页、Alt+Tab、任务栏 | 窗口的 `WM_SETICON`（谁拥有窗口就用谁的图标） | `gui.py` 里 `app.setWindowIcon` / `w.setWindowIcon` + `SetCurrentProcessExplicitAppUserModelID`，让任务栏把窗口归到自己名下而不是 `pythonw.exe` |
| 任务管理器「详细信息」页、资源管理器 | exe 的 PE 资源（`RT_GROUP_ICON`） | `scripts\set_exe_icon.py` 把 `assets\icon.ico` 写进 `runtime\AP-Url.exe` |
| 项目根的 `AP-Url.exe`（启动器） | csc 编译时 `/win32icon` 嵌进去 | `build_launcher.ps1` 自动带 |

`runtime\AP-Url.exe` 是 `pythonw.exe` 的字节副本，所以「详细信息」那一列原来读到的还是 Python 的图标、`FileDescription` 也还是 "Python"。`scripts\set_exe_icon.py` 用 Win32 的 `BeginUpdateResource / UpdateResource / EndUpdateResource` 原地替换 `RT_ICON` + `RT_GROUP_ICON`（这正是不联网的 rcedit 干的事），`make_runtime.ps1` 每次重建 `runtime\` 后都会自动调它，换图标不用重新编译任何东西：

```powershell
.\make_runtime.ps1     # 复制解释器 + 生成 _pth + 替换图标
```

只有 exe 名字（`FileDescription` 之类的版本信息）还是 Python 的，那个字段在 `RT_VERSION` 里，结构和字符串表都得手工拼，成本高、日常看不到，没做。

换完图标如果资源管理器还显示旧图，那是 **Windows 图标缓存**在作怪（`iconcache_16/32/48/256/768.db` 按尺寸分库存，列表视图和超大图标各读一条）。exe 本身没问题 —— 用 `PrivateExtractIcons` 从 exe 里直接抓 16/32/48/256，四个尺寸都是新图。清缓存：

```powershell
ie4uinit.exe -show
Stop-Process -Name explorer -Force
Remove-Item "$env:LOCALAPPDATA\Microsoft\Windows\Explorer\iconcache_*.db" -Force
Start-Process explorer.exe
```

`build_launcher.ps1` 保持纯 ASCII 有一个原因：Windows PowerShell 5.1 读「无 BOM 的 UTF-8」会按 GBK 解码，脚本里的中文注释会变乱码，连带把字符串引号弄坏，`& $csc` 那几行直接解析报错（"必须在 / 运算符后面提供一个值表达式"）。改脚本时别再塞中文进去。

想换成免装 Python 的绿色包（自带运行时、约 74 MB 单文件）也能做，那是 PyInstaller 单文件打包；但既然你自己机器上库都装齐了，启动器这条路更轻，改代码也不用重新打包。

命令行子命令（`state` / `report`）直接用 `python run.py ...` 跑。


## 角色头像

分析页的五星卡片会显示头像。头像不是按名字去猜，而是走了一条更硬的路：wiki 上官方立绘缩略图的文件名就是游戏内资源名 `Tex_icon_hero_get_<物品ID>.png`，而 `data/mappings.json` 里每条记录正好有 `1:<物品ID>` 这个键 —— 所以直接拿 ID 拼文件名去取，OCR 把名字纠错错了也不影响。

```bash
python scripts/fetch_avatars.py            # 抓全部（约 24 个角色）
python scripts/fetch_avatars.py 法兰塔 枫糖  # 只补某几个
```

- 图片缓存到 `data/avatars/`，**不进 git**（版权 + 体积）；映射表 `data/avatars.json` 入库。
- 缓存不在时，报告页会直接引用 wiki 的图片 URL，联网也有图；断网才退回名字首字的色块。
- `岚境之灵`、`焰境之灵`、`魂引` 这类是道具/灵装，wiki 上没有 `hero_get` 图标，因此仍然显示首字占位。

图片来源是 B 站 wiki（`wiki.biligame.com/ap`）的 MediaWiki API：先按 `Tex_icon_hero_get_<ID>` 查 `File:` 命名空间拿到缩略图地址（256 px），再下载。不抓 HTML、不猜 hash 路径，所以脚本很轻，角色更新后重跑一次就行。

## 限定角色与不歪率

出金到底算不算「歪」，取决于这期 UP 的是谁，工具没法替你猜，所以做成手选：

**数据页 → 统计口径 → 限定角色 → 选择…**，弹窗按 3 列列出所有角色，勾上你认的限定/UP 角色，保存到 `data/banners.json`（属于个人设置，不进 git）。

选完之后：

- 分析页四宫格多出「不歪率」和「歪」两格，不歪率 = 中 UP 金数 / 判定过的金数
- 每张五星卡片右上角标 `UP`（金色）或 `歪`（红色）
- 一个都不勾就不显示这两格，不会硬算

判定按名字精确匹配（会先去掉 `法兰塔(4星)` 这种 OCR 尾巴），所以改名/换皮不影响已有记录。

## 增量导入与防重合

数据页提供 **本地历史自检**（建议、预览、备份后修正与恢复）、日志导出，以及作者公共资源包导出/导入。所有记录保存统一在覆盖前备份上一份记录和状态。详见 [自检、日志与分发说明](docs/history-audit-and-distribution-2026-11-29.md)。

数据页支持 **JSON 新增导入**：先显示格式示例，再适配、预览和确认；重复导入去重，写入前自动备份。详见 [JSON 示例](docs/json-import-example.json) 与 [校准、导入和角色管理说明](docs/analysis-import-update-2026-11-29.md)。

扫描条数与本地档案不一致时可勾选「完整重扫并校准」。读齐全部页且行数正常后，扫描覆盖时间区间以新结果为准，修正旧 OCR 残留；区间外历史与用户 JSON 新增保留。

角色管理可手动补充或显式同步 Wiki，按星级筛选，独立设置限定/常驻身份、转常驻日期与历史 UP 时间段。分析条目下的小字默认隐藏，可切换详情或四星角色数；数据统计下方展示五个卡池的纵向总结。

第一次是全量，之后每次只翻到「上次记到的那一条」为止。

**去重不能用时间**：一次十连的 5 条记录时间戳完全相同（`12:22` / `01:48`），时间做不了边界，也做不了 key。所以用**计数配额**：

```
fingerprint = 时间 | 类型 | 名称 | 星级      ← 同一分钟同名同星会完全撞车
旧数据里某个 fingerprint 有 n 条  →  这次最多放行「超出 n」的部分
```

这样做的好处是用户来回翻页、主手动模式反复抓同一页，都不会产生重复记录；也不需要依赖「记录时间」做边界（游戏有 1 小时延迟，最新记录时间不等于导入时刻）。

手动采集在读到页码时按「卡池分类 + 页码」去重，同一页来回翻只接收一次；不同页上相同的抽卡记录仍会保留。页码未读到时只能按整页内容去重，因此两页内容完全相同时仍有歧义。

停止条件（三个，任一命中即结束该池）：

1. 某一页的行指纹与已有记录头部重合（遍历到旧数据了）；
2. 读取的页码表明当前页等于总页数；
3. 没有读到页码时，用右箭头亮度作兜底判断。

点击并重试后仍没有翻动属于自动操作失败，不标记为完整扫描。具体修复与验证见 [采集问题分析](docs/collection-review-2026-11-29.md)。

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

## 公共资料更新

公共资料可通过「数据 → 更新数据」从 GitHub 下载作者维护的角色目录、分类、词典和列表头像。作者同步 Wiki 并微调后，运行 `python scripts/publish_data.py`，审阅并推送 `public-data/` 即可发布资料更新。用户无需操作 Wiki，也不必重新下载 EXE。详见 [公共资料更新与统计说明](docs/github-data-and-statistics-2026-11-29.md)。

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
  avatars.json    名字 → 头像文件 / wiki 链接
  avatars/        头像缓存（脚本抓的，不进 git）
  banners.json    限定角色名单（界面上勾选，不进 git）
  learned_names.json  运行时学习到的新名字（可选）
  records.json    抽卡记录
  state.json      导入进度
  report.html     分析页（运行时生成）
assets/
  icon.ico        exe 图标（两个 exe 都用它：build_launcher.ps1 / make_runtime.ps1）
scripts/
  fetch_avatars.py   抓角色头像
  set_exe_icon.py    把 icon.ico 写进 runtime\AP-Url.exe 的 PE 资源
runtime/          解释器改名副本 + dll（make_runtime.ps1 生成，不进 git，约 7 MB）
run.py            免安装入口（启动器就是跑它）
launcher.cs       启动器源码
build_launcher.ps1  编译启动器
make_runtime.ps1    生成 runtime\（进程名 + exe 图标都靠它）
requirements.txt  依赖（读屏 + OCR + 界面一次装完）
```

## 免责

仅供查询**自己的**抽卡记录。数据只存本地，不上传任何服务器。模拟点击的风险自担。请遵守游戏用户协议。
