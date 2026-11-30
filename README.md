# AP-Url · 蓝色星原观测档案

《蓝色星原：旅谣》的 Windows 本地抽卡记录采集与分析工具。通过截图和 OCR 读取游戏中的观测历史，支持自动翻页、手动翻页、多账号档案和工具内分析。

不注入游戏进程、不读取或修改游戏内存、不拦截游戏网络流量。个人抽卡记录保存在本机；独立版可后台检查软件新版本，公共资料更新和 Wiki 同步按用户操作联网，不上传个人抽卡记录。

[项目地址](https://github.com/33kurumi/AP-Url) · [抽卡顺序与历史保留规则](docs/draw-order-and-retention.md) · [JSON 导入示例](docs/json-import-example.json)

> 普通用户使用 Release 中的 `AP-Url-v<版本>-windows-x64-<时间戳>.exe` 单文件独立版，已内置 Python、界面依赖和 OCR 模型。仓库根目录约 208 KiB 的旧 `AP-Url.exe` 仅供源码启动，两者用途不同。

## 功能

- 自动点击分类和翻页；也可只截图，由用户手动翻页。
- 优先 DXcam／DXGI 抓屏，失败回退 MSS，兼容可捕获的全屏画面。
- 多账号 JSON 档案、增量结束点对齐、180 天窗口外历史保留。
- 工具内的抽卡总结、卡片模式、数据统计，无需打开浏览器。
- 最近 UP／常驻五星、出金间隔、已垫抽数、分布参考线、常见四星角色、观测节奏。
- JSON 适配导入、预览、自检、写入前备份和备份恢复。
- Ctrl＋滚轮缩放、定位当前账号数据文件、五池总结长图导出、运行日志导出。
- 从 GitHub 一键更新作者维护的公共角色资料、默认分类、词典和头像。
- 独立版自动检查软件新版，支持查看说明、下载校验、工具内安装重启和旧程序备份。

## 安装与启动

### 普通用户：单文件独立版

1. 从 [GitHub Releases](https://github.com/33kurumi/AP-Url/releases) 下载 `AP-Url-v<版本>-windows-x64-<时间戳>.exe`。
2. 放到自己可管理的文件夹，双击运行并接受 Windows 管理员授权。
3. 无需安装 Python 或下载依赖；首次运行会在 EXE 同级创建 `data/`，用于保存个人档案、设置、日志和公共资料更新。

单文件版适用于 Windows 10／11 x64。启动时会临时解压运行库，首次启动可能需要稍等；运行时的临时文件与长期保存的 `data/` 分开。移动工具时，连同同级 `data/` 一起移动；只删除 EXE 不会删除个人档案。

角色目录和头像随独立版提供一份公共资料，后续可在数据页从 GitHub 更新；首次使用不需要先同步 Wiki。游戏记录采集仍要求本机运行游戏，独立版没有改变采集方式。

### 开发者：源码环境

- Windows 10／11；目前已在 Windows 11、Python 3.12 64 位环境验证。
- 项目声明 Python 3.10+，推荐使用 Python 3.12 64 位。
- 首次安装依赖需要网络。OCR 模型随 RapidOCR 依赖提供，无需另找模型文件。

下载完整项目并解压，或克隆仓库。在项目根目录打开 PowerShell：

```powershell
git clone https://github.com/33kurumi/AP-Url.git
Set-Location AP-Url
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py gui
```

已经下载 ZIP 的用户从创建 `.venv` 开始执行即可。没有 `py` 命令时，用已安装 Python 的完整路径替代 `py -3.12`。安装和运行使用同一个解释器，不需要激活虚拟环境。

Release 附带的源码 ZIP 不含旧的小启动器，可直接运行 `run.py gui`，或按下文执行 `build_launcher.ps1` 生成源码启动器；普通用户应下载独立 EXE。

依赖包含 PySide6、QFluentWidgets、RapidOCR、ONNX Runtime、OpenCV 和 Windows 截图／输入组件，体积会明显大于小启动器。

### 源码方案的双击启动器

安装好依赖后，双击项目根目录的 `AP-Url.exe`。启动器嵌入管理员清单，普通权限下会由 Windows 弹出 UAC 确认；拒绝授权则不启动。

如果游戏以管理员权限运行，自动模拟点击需要工具具有相应权限。从终端直接运行 Python 时，应使用管理员终端。权限一致不保证游戏一定接收模拟输入，程序仍会检查实际翻页结果。

启动器会优先查找本地 `runtime`，然后尝试 `APURL_PYTHON`、`python.txt`、项目虚拟环境和本机 Python。首次用户不需要 `runtime`；不要复制作者电脑生成的运行时目录。

启动失败或缺包时，使用终端查看错误：

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe run.py gui
```

## 采集记录

1. 打开游戏的「概率说明 → 历史记录」，保持游戏可见且未最小化。
2. 工具进入「采集」，选择自动或手动模式、卡池和节奏。
3. 从该卡池第 1 页开始。首次建立可靠顺序，需要连续采到末页。
4. 开始后工具沉到底层，游戏切到前台；结束后工具恢复并刷新分析。

| 操作 | 行为 |
|---|---|
| 自动切页 | 脚本点击分类和右箭头，核对页码、行数及分类 |
| 手动切页 | 用户翻页；稳定画面排队识别，不必逐页等 OCR 完成 |
| F8 | 开始采集；采集中不会重复启动任务 |
| F9 | 停止继续抓图，处理已捕获页面并收尾 |
| 恢复正常 | 结束采集并解除置底，恢复工具窗口；不是暂停后原地继续 |
| 完整重扫并校准 | 用户核验后主动使用；普通扫描不会因总数差自动开启 |

手动抓图默认间隔 0.08 秒，需要连续两帧稳定。动画、截图和 OCR 耗时也会影响采集速度；翻页太快、画面未稳定或被遮挡仍可能漏采。日志显示已捕获与待识别页数。F9 后需要等待队列处理结束。

自动翻页发现同页时先等待重读，不盲目补点。跳页、缺行、分类未切换或五星判定冲突会阻止接受异常结果，不把失败当作扫描完成。尚未验证的结果可能仅留在诊断日志中，不保证 F9 前每张截图都能合并进档案。

### 全屏与兼容性

默认优先 DXGI Desktop Duplication，失败时回退桌面截图。无需固定要求关闭全屏，但独占全屏、HDR、驱动、远程会话或遮挡可能影响捕获。遇到黑帧会重试并提示；无边框全屏可作为兼容选项。

### 配置

可参考 `config.example.yaml`，在项目根目录创建 `config.local.yaml`，或用 `gui --config` 指定文件。配置不会自动上传。

完整采集遇到 `max_pages` 上限时，应核对窗口页数并调整配置中的 `max_pages`；不要把上限中止当作完整历史。需要观察页码变化和停止原因，不能只看“已到末页”。

## 分析页面

### 概览

- **最新 UP**：最近从弦定观测或羁点观测抽到的五星。
- **最新常驻**：最近从角色常驻、灵子常驻或新手观测抽到的五星。
- 两项均依据抽到时的卡池分类，悬停看来源和时间；不是 Wiki 当前最新角色，也不是当前正在运行的卡池预告。没有这类记录时显示占位。
- 总体平均出金排除新手池和当前未完成的已垫区间。例：75、30（新手）、35，对应 `(75+35)/2=55` 抽/金。
- 每个卡池自身的平均单独计算，没有五星时显示横线。

### 三种视图

| 视图 | 内容 |
|---|---|
| 抽卡总结 | 五星汇总、卡池切换、已垫和逐次出金进度条 |
| 卡片模式 | 五个卡池纵向分组，显示总抽数、每金花费、五星数及最新在前的头像卡片 |
| 数据统计 | 四池统计表、出金分布、最快／最久出金、四星统计、观测节奏和底部五池总结 |

统计表顺序为弦定观测、羁点观测、角色常驻、武器常驻，不含新手池。表格中的“武器常驻”对应游戏内部的“灵子常驻”；其它采集分类仍保留游戏原名。

条目详情默认隐藏，可切换为出金详情或本段四星角色数量。普通滚轮用于上下滚动，不切换卡池标签。

### 统计口径

- 已确认出金间隔按同一卡池的抽卡序号差计算，普通名称和三星／四星校正不会增加抽数或移动五星位置。
- 旧 OCR 顺序未确认、缺页、断档或五星位置冲突时显示待核验，不输出确定的间隔。相关区间未核实时，总体平均及最快／最久结果也可能暂不显示。
- 出金分布排除新手池和待核验区间。九个十抽档的统一参考概率是：

```text
(1.3, 1.2, 1.1, 1.0, 0.9, 0.8, 2.2, 4.0, 1.5) / 14
```

各档概率之和为 1；横虚线的期望个数＝该档概率×个人有效五星数。它是项目采用的参考分布，不声称是官方逐抽概率分布。

- 角色池 58.3 抽、武器池 46.7 抽是另外展示的参考均值，不等于个人实测平均，也不用于反推上述九档概率。
- “十抽内连金”统计相邻五星间隔不超过十抽的次数。记录没有十连批次 ID，不能据此确定同一十连多金。
- 四星间隔为总抽数／四星总数；常见四星角色只统计角色类型，按数量展示前十二种。
- 观测节奏最多显示最近 180 个自然日，日期缺口补零，当天出金显示金色；悬停可看当天数量。
- 不歪率依赖已配置的角色和历史 UP 规则。角色是否限定与当期是否 UP 分开处理；不知道的规则不应随意补成确定结论。

### 缩放、定位和截图

- Ctrl＋滚轮缩放分析页，范围 40%～200%；也可使用「−／比例／＋」。
- 点击比例或 Ctrl＋0 恢复 100%；比例和详情选项会记住。
- 「定位数据文件」或数据页「定位 JSON」会选中当前账号的记录文件。
- 「导出五池长图」包含统计页底部五个卡池总结及屏幕外记录，遵循当前详情选项，不受滚动位置和页面缩放影响。
- 图片默认保存到 `data/exports/`，可自选位置。超长图分块渲染为同一张 PNG，不自动上传。
- `导出 HTML` 是另存分析副本，日常使用不需要浏览器。

窗口大小、位置和最大化状态也会在退出后保存。

## 增量、180 天窗口和备份

**游戏展示窗口不等于本地累计历史。** 本地允许保存超过 180 天的记录。

1. 已验证档案按上次最新序号和时间对齐结束点，只接收之前没有的新位置。
2. 对应位置的名称等属性可以校准；普通文字变化不是新增抽卡的依据。
3. 即使自然扫完整个当前窗口，也保留没有出现在窗口中的更老序号。
4. 本地总数与窗口数不同只作核验提示，不自动触发全量覆盖或删除。
5. 结束点过期、顺序无法唯一对齐、五星边界冲突时，本次结果待核验，旧历史和结束点不前移，不猜跨断档抽数。
6. 旧格式 OCR 档案缺少可靠序号时，由用户核验后主动完整校准。首次校准保留范围外历史和 JSON 手动新增；接近 180 天截断边界而无法安全定位时拒绝覆盖。

每次接受的记录写入前，先备份旧 records 与对应 state，再原子替换主文件。备份失败则不替换。首次创建没有上一份可备份；备份不会自动清理。

数据页提供自检、建议预览与备份恢复。疑似错字、重复、序号缺口和窗口数量差都需要结合证据核验，不会默认自动删除。恢复整个旧备份会同时回退该账号其它卡池，操作前注意预览。

详见 [抽卡顺序与历史保留规则](docs/draw-order-and-retention.md)。

## JSON 导入

进入「数据 → JSON 新增导入」：先查看格式示例，选择文件或粘贴 JSON，再适配预览、确认新增。编辑输入后需重新预览。

```json
{
  "uid": "123456789",
  "records": [
    {
      "pool_category": "弦定观测",
      "time": "2026-11-26 12:00",
      "name": "涂山小玉",
      "type": "角色",
      "stars": 5
    }
  ]
}
```

支持常见容器和字段别名、卡池分组、星级写法、时间格式与数量展开；未知分类要求指定，不猜其它游戏编号。非法字段、混合 UID 或无法识别的结构会提示，不能承诺任意 JSON 都能无条件适配。

导入按数量去重、写入前备份。外部 JSON 的顺序以提供的数据为基础，不等于截图验证；混入无法定位的历史时可能需要核验。示例 UID 为虚构值。

## 文件位置与隐私

| 路径 | 用途 |
|---|---|
| `data/records.<UID>.json` | 当前账号抽卡记录；通用档案是 `records.json` |
| `data/state.<UID>.json` | 结束点、扫描状态；通用档案是 `state.json` |
| `data/backups/` | 历次记录与状态备份 |
| `data/banners.json` | 本地角色分类和历史 UP 配置 |
| `data/characters.wiki.json`、`characters.local.json` | 本地 Wiki 缓存和手动角色目录 |
| `data/ui_preferences.json`、`window-state.json` | 分析显示和窗口偏好 |
| `data/debug/` | 文本日志、逐页 JSONL 和诊断图片 |
| `data/exports/` | 导出的长图 |
| `data/software-update.json`、`data/updates/` | 软件自动检查开关、下载缓存与更新助手日志 |
| `.apurl-update-backups/`（EXE 同级） | 自动升级前的旧 EXE；与抽卡 JSON 备份分开 |
| `data/resources/` | 已下载公共包及当前生效指针 |
| `data/mappings.json`、`avatars.json` | 公共种子词典与头像索引 |
| `data/avatars/` | 作者本地下载的头像缓存 |

个人记录、状态、规则、缓存、日志、图片导出和备份已加入 `.gitignore`。日志可能包含 UID、物品、时间及文件路径，公开反馈前自行检查。程序不会自动上传这些内容。

## 更新公共资料

### 用户

点击「数据 → 从 GitHub 更新公共资料 → 更新数据」。完成后自动刷新分析，失败则继续使用原资料。

下载内容是作者维护的词典、角色资料、默认分类和头像；个人记录、备份、自定义角色分类和个人 UP 规则保留。用户不需要操作 Wiki、填写 token 或手动导入 ZIP。离线时可导入作者提供的资源包作为替代方式。

**“更新数据”不更新程序代码，也不安装 Python 或依赖。** 用户已有自定义分类时，它会优先于作者默认值。

### 作者

1. 在角色管理中同步 Wiki，检查星级、分类和转常驻日期，微调后保存。
2. 更新角色一览头像，再生成发布包：

```powershell
.\.venv\Scripts\python.exe scripts/fetch_avatars.py
.\.venv\Scripts\python.exe scripts/publish_data.py
```

3. 审阅生成的 `public-data/manifest.json` 和它指向的 `resources-<校验值>.zip`，一起提交并推送到 `main`。

```powershell
git add -- public-data
git diff --cached --stat
git commit -m "Update public character resources"
git push origin main
```

首次启用更新功能，还必须提交对应程序代码，之后仅更新资料通常不需要重编启动器或发布程序新版本。

默认清单地址：

```text
https://raw.githubusercontent.com/33kurumi/AP-Url/main/public-data/manifest.json
```

只上传 Release 附件不会更新这个地址。脚本只生成文件，不自动提交或推送 GitHub；分支或仓库变更时也要调整客户端地址。

公共包排除 UID、records、state、个人 UP 期次和日志，包含作者确认的默认角色分类。客户端下载时校验大小、SHA-256、包内文件清单，再切换生效版本。确认没有清单引用后才清理旧 ZIP，不要全局忽略 `*.zip`。

### Wiki 与图片来源

元数据从 [蓝色星原 BWIKI](https://wiki.biligame.com/ap/角色一览) 的角色目录和模板字段读取，保存为本地缓存；头像采用角色一览的 `Tex_icon_hero_l_<ID>.png`，通过 MediaWiki `imageinfo` 查询真实图片地址，不拼接 CDN 哈希路径。

例如涂山小玉 ID 为 `101010`，对应 `File:Tex_icon_hero_l_101010.png`。单独更新头像可传名称：

```powershell
.\.venv\Scripts\python.exe scripts/fetch_avatars.py 涂山小玉 源千代
```

Wiki 同步不自动替代用户确认过的分类；目录与头像分开维护。未来角色可先进入目录，但不因此成为“最新抽到的 UP”。新卡池、灵子和词典条目未必能靠角色 Wiki 同步全部补齐，需作者检查维护。

## 更新工具程序

从 **v0.1.1** 起支持工具内软件更新；“更新数据”仍只更新公共角色资料。

**独立版**：在「数据 → 软件版本更新」点检查更新。启动时及运行期间每 6 小时也会在后台检查，可关闭自动检查；离线或限流时继续使用当前版本。只检测 GitHub 的正式 Release，草稿和预发行版不自动推荐，不会因版本更旧而降级。

确认更新说明后点「下载新版」，可查看进度和取消。校验通过后点「安装并重启」：工具先结束自身，由独立助手等待 EXE 解锁，备份旧程序、替换当前入口并启动新版本。采集和公共资料更新期间不安装；个人记录、规则、备份和设置保留。当前入口文件名保留，实际软件版本以数据页显示为准。

更新器优先使用同名 `.sha256` 附件；没有该附件时使用 GitHub API 提供的资产 SHA-256。两者都没有则提示作者补齐，不安装未经校验的文件。普通用户不需要下载或打开 `.sha256` 文件。

旧 EXE 保存在同级 `.apurl-update-backups/`，新版本无法启动时会尝试恢复旧程序；如果新进程仍在运行但没有确认就绪，不强行终止它，状态写入 `data/updates/jobs/` 供核验。下载包及状态在 `data/updates/`，确认更新正常后可自行清理旧下载缓存和 EXE 备份。

**v0.1.0 首次升级**：旧版尚无更新器，须手动下载一次 v0.1.1 或更高版本，放到原文件夹并保留 `data/`。之后才可使用工具内更新。手动升级仍始终可用。

**源码版**：下载完整新项目，保留旧版本以便回退，不能只替换小启动器。

1. 退出旧工具，先备份整个旧 `data/`。
2. 将记录、状态、banners、手动目录、偏好、backups、resources 等个人数据迁到新版对应位置。
3. 保留新版公共种子文件，不要用旧 `mappings.json`、`avatars.json` 覆盖；公共资料可重新点更新。
4. 新文件夹重新创建 `.venv` 并安装依赖；不要移动复制含旧绝对路径的 `.venv` 或本机 `runtime`。
5. 核对 UID、记录数和出金间隔，再自行清理旧版本。数据格式变动应遵循当次版本的迁移说明。

## 技术实现

### 技术栈与职责

| 层次 | 实现 | 职责 |
|---|---|---|
| 启动 | 独立版 PyInstaller 引导；源码版 C#／.NET Framework；Windows UAC manifest | 独立版加载内置运行库；源码小启动器查找 Python 并传入 `run.py` |
| 桌面界面 | Python、PySide6、QFluentWidgets | 导航、采集控制、多账号档案、原生分析和对话框 |
| 系统交互 | Win32／ctypes、pywin32、PyAutoGUI | 查找游戏窗口、处理 DPI／输入权限、切前台与模拟点击 |
| 截图 | DXcam／DXGI，MSS 回退 | 获取游戏所在屏幕区域，在线程内复用并释放截图资源 |
| 图像与文字 | OpenCV、NumPy、RapidOCR／ONNX Runtime | 定位面板与行列、识别文本、判定星级和检查画面稳定性 |
| 数据与统计 | Python 数据模型、本地 JSON | 校验页面顺序、增量对齐、备份、统计和疑点核验 |
| 公共资料 | MediaWiki API、GitHub HTTPS、ZIP／SHA-256 | 作者维护目录和头像，用户拉取经过校验的公共包 |
| 软件更新 | GitHub Releases API、后台线程、独立 PowerShell 助手 | 比较版本、流式下载及校验，退出后替换程序并确认启动 |

这是本地桌面程序，正常分析不启动 HTTP 服务，也不把浏览器当作主界面。HTML 模板只用于另存报告。

### 从截图到统计

1. **定位和抓图**：查找游戏窗口并取得物理像素坐标，检查权限和有效画面；DXGI 不可用时尝试 MSS。面板定位使用亮度、饱和度及连通区域，较大画面先缩小进行定位，再映射回原图。
2. **页面解析**：裁剪记录区域和底部页码，OCR 返回文本、坐标及置信度；按表头／相对列位置和纵向位置组装记录，统一时间、括号及名称写法。词典用于名称校准，五星还会结合背景颜色检查冲突。
3. **采集验证**：自动模式点击后核对页码是否前进；手动模式只接收稳定画面。连续页码、每页行数、分类、时间顺序和五星判定共同决定页面是否能被接受，回退猜出的页号不能充当顺序证据。
4. **对齐并落盘**：把新扫描与本地旧序列的重叠段对齐，确认唯一结束点后新增前缀，并校准对应位置的属性；先备份旧数据，再替换记录文件，最后更新扫描状态。
5. **展示**：`report.build_stats()` 生成各视图共用的统计结构，原生控件绘制概览、卡片、进度条和图表；另存 HTML 也使用这份统计结构。

OCR 不是固定速度的逐帧识别。采集运行在 `QThread`，通过信号通知界面；手动模式另设抓图线程，将稳定截图落临时文件后排队，由识别端依次消费。这样抓图不必等待每页 OCR，F9 后仍要处理已捕获队列。DXGI／MSS 对象在所属线程创建和释放，避免跨线程复用原生截图资源。

### 抽卡身份与出金边界

游戏记录只有分钟时间，没有可直接读取的唯一抽卡 ID。同一分钟出现相同名称完全可能，不能简单按“时间＋名称”去重。

| 字段 | 含义 |
|---|---|
| `pool_category`、`time`、`name`、`type`、`stars` | 卡池分类、时间及可展示属性 |
| `page`、`row` | 本次截图中的页码和行号；翻页窗口变化后不代表永久身份 |
| `position_verified` | 该页位置和行完整性是否已核验 |
| `draw_index` | 本账号、同一卡池内校准后的持久抽卡序号 |
| `raw_name`、`suspect` | 原始 OCR 文本与疑似错误标记 |
| `gold_conflict`、`source` | 五星证据是否冲突，以及 OCR／JSON 等来源 |

已验证序列的新增判断使用连续位置、时间和“是否五星”的结构，普通名称及三星／四星区别不决定新增数量。两个金之间的抽数按 `draw_index` 差计算，因此中间的名称校准不会移动金的位置。首个金只能以已保存序列起点为基准，不能推断尚未保存的历史。

重复时间造成多种对齐可能、重叠段不足或结束点已过期时，程序保留旧历史并提示核验，不用总数差倒推出缺失记录。外部 JSON 没有截图证据，可信程度受原文件顺序和内容限制。完整规则见[抽卡顺序与历史保留规则](docs/draw-order-and-retention.md)。

### 界面、缩放和长图

分析内容作为 `QGraphicsProxyWidget` 嵌入 `QGraphicsView`，通过变换实现 Ctrl＋滚轮缩放；内容布局仍使用原生 Qt 控件。三种分析视图只构建当前所选内容，避免隐藏视图的最小高度和四星换行干扰布局。

导出时重新构建五池总结，按完整内容高度渲染，分块抓取控件并逐行压缩写入同一张 PNG。它不是桌面截屏，所以不受当前滚动位置、可见区域及分析缩放影响。

### 本地数据与公共资料的边界

个人记录、扫描状态、偏好和备份以 JSON／本地文件保存，不依赖数据库。记录替换前会备份旧 records 和对应 state；records 与 state 分别通过临时文件替换，并非跨两个文件的数据库事务。

作者侧的 Wiki 缓存和微调结果经 `publish_data.py` 筛选成公共包，清单给出 ZIP 文件、大小和 SHA-256。客户端先检查下载及包内内容，再切换生效版本；个人角色分类和历史 UP 配置优先于作者默认值。这里更新的是资料，不执行下载的代码，也不更新启动器或 Python 依赖。

## 构建、发布与开发

### 构建 Release 单文件版

使用 Windows x64、Python 3.12，在项目根目录执行：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_release.ps1 -Python .\.venv\Scripts\python.exe
```

生成于 `release-artifacts/`：

- `AP-Url-v<版本>-windows-x64-<时间戳>.exe`：用户下载的独立单文件。
- 同名 `.sha256`：下载校验值。
- 默认不另生成源码 ZIP：GitHub 按 Release 标签对应提交自动提供 `Source code (zip)` 和 `tar.gz`。若需要额外保存当前工作区快照，给 `build_release.ps1` 加 `-SourceZip`，或给 Python 构建脚本加 `--source-zip`。

时间戳使用北京时间，格式为 `YYYYMMDD-HHMMSS`，同一轮的 EXE、校验文件和可选源码 ZIP 使用相同时间戳。例如 `AP-Url-v0.1.1-windows-x64-20261201-010000.exe`。

`build/` 是打包中间目录，包含依赖分析缓存、临时资源、未压缩验证版及诊断版本；正式产物在 `release-artifacts/`。发布成功后可以删除整个 `build/`，不影响独立 EXE 或个人档案。下次构建需装齐 `requirements-build.txt`，并重新生成中间文件；首次重建会较慢。两目录都已加入 Git 忽略，不应把大型缓存提交到仓库。

作者当前机器的 `build/build-tools/` 保留了一份不足 1 MiB 的 PyInstaller 扩展规则，用于兼容本机不完整的 hooks 安装。构建脚本优先使用正常安装的规则，仅在缺失时自动使用这份副本，并传给打包子进程。清理缓存时可只保留该目录，其余中间文件会重新生成；换电脑时应按 `requirements-build.txt` 正常安装构建依赖。

构建先校验 `public-data/manifest.json` 引用的公共包，只将白名单内的词典、目录和头像作为内置资料，不复制作者本机整个 `data/` 或 `runtime/`。运行依赖由 PyInstaller 收集，去除未使用的大型框架、浏览器模块和 OpenCV 视频解码插件；保留截图、图片、OCR 和原生界面所需组件，不使用 UPX。

版本号读取 `apurl/__init__.py` 的 `__version__`，命令行自动共用该版本；发布时同时更新 `pyproject.toml`。先完成源码审阅、回归与构建，再提交并推送用于构建的源码，给对应提交打同版本标签（例如 `v0.1.1`）。Release 上传独立 EXE 即可；建议附上脚本生成的小型 `.sha256` 作为兼容校验方式，GitHub 有资产摘要时不强制要求该附件。标签版本必须与 EXE 文件名内版本一致，附件使用构建脚本生成的命名规则，软件更新器据此识别。构建脚本不提交或上传 GitHub。

单文件嵌入管理员清单，正常双击会在启动前由 Windows 请求 UAC；已提权时直接启动。用户只接触一个 EXE，无需仓库中的小启动器或本机 runtime。入口另带权限检查作为兜底。

打包后可运行显式诊断 `--self-test <结果JSON路径>`：使用临时样本检查包内依赖、真实 OCR 推理、分析视图、导出和备份，不点击游戏、不联网，也不读取个人抽卡记录；Release EXE 的诊断同样受其管理员清单约束。受限自动测试环境可用 `APURL_BUILD_VALIDATION=1` 构建相同依赖载荷的目录验证版，不提权且无需单文件解压；该目录版不是交付给用户的产品。离屏诊断通过后仍应在目标机器验收游戏采集。

### 启动器和本机运行时

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build_launcher.ps1
```

`build_launcher.ps1` 使用 Windows .NET Framework 的 C# 编译器生成根目录 `AP-Url.exe`，嵌入图标与管理员 manifest。改启动入口、manifest 或图标时重编；只改 Python 页面或识别代码通常无需重编小启动器，但仍需向用户交付新源码。

`make_runtime.ps1` 是可选的本机工具：复制解释器与 DLL，让进程名显示为 AP-Url。生成的 `_pth` 仍指向本机 Python 的标准库和依赖，**不是可分发的便携 Python**。不要把作者本机 runtime 当作用户依赖包。

### 源码方案中两个同名 EXE 的区别

| 文件 | 实际身份 | 作用与使用方式 |
|---|---|---|
| 根目录 `AP-Url.exe`（约 208 KiB） | 由 `launcher.cs` 编译的 C# 启动器 | 用户双击的入口；申请管理员权限，找到解释器，传入 `run.py`，启动后退出 |
| `runtime/AP-Url.exe`（当前约 288 KiB） | 复制并更换图标的 `pythonw.exe` | 真正执行 Python 代码的解释器；由外层启动器调用，任务管理器中因此显示 AP-Url，不应作为用户双击入口 |

默认调用关系：根目录启动器 → `runtime/AP-Url.exe run.py` → `apurl.cli` → 图形界面。没有本机 runtime 时，启动器依次尝试环境变量、`python.txt`、项目虚拟环境及本机 Python。

`runtime/` 中各部分的作用：

- `AP-Url.exe`：解释器进程，不包含项目业务代码；单独运行也不会自动知道要执行 `run.py`。
- `python312.dll`、`python3.dll`、`vcruntime*.dll`：对应 Python 版本的解释器核心和原生运行库。
- `python312._pth`：指定标准库、DLL 扩展和第三方依赖的位置，目前仍引用生成它的电脑上的绝对路径。
- `packages/`：可选的本地依赖覆盖目录；当前含 DXcam，`apurl/__init__.py` 会优先加入模块搜索路径。它不是所有依赖的完整副本。

所以根目录 EXE、小体积 runtime、项目源码和已安装依赖各有职责；当前不是两个互相独立的完整软件。内层解释器不负责弹出 UAC，正常由外层启动后继承其权限。`runtime/` 已被 Git 忽略；当前机器仍使用它，不应作为无用文件清理。Python 升级或移动后需要重新生成并检查依赖覆盖目录兼容性。

以上两个 EXE 是源码运行方案；Release 单文件使用 `packaging/entry.py` 和 `packaging/release.spec` 构建，已包含解释器和依赖，不经过这两个旧入口。

### 测试

在项目根目录执行：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -m compileall -q apurl scripts tests
git diff --check
```

回归测试主要使用模拟画面和离屏 Qt，不会自动点击真实游戏。测试覆盖抽卡顺序、滚动窗口、五星边界、增量合并、导入、备份、界面切换、缩放和长图导出；通过测试不等于所有显卡与游戏显示模式均已实机验收。

### 发布源码版

审阅并提交完整源码后，可从对应提交导出源码 ZIP，避免混入本地环境和个人数据：

```powershell
New-Item -ItemType Directory -Force release-artifacts | Out-Null
git archive --format=zip --output=release-artifacts/AP-Url-source-vX.Y.Z.zip HEAD
```

替换真实版本号；`git archive HEAD` 不包含未提交修改。正常在 GitHub 发布时可直接使用其自动生成的标签源码包，不必重复手工上传。关键是该标签必须指向实际打包的代码提交，不能让自动源码与 EXE 版本不一致。程序发布与公共资料发布是两个独立流程。

### 代码布局

| 路径 | 内容 |
|---|---|
| `apurl/parser.py`、`layout.py`、`ocr.py` | 截图文本、表格位置和星级解析 |
| `apurl/capture.py`、`screen.py`、`walker.py`、`session.py` | Windows 输入、抓屏、翻页和采集流程 |
| `apurl/draw_sequence.py`、`store.py` | 抽卡身份、结束点对齐、历史保留与备份 |
| `apurl/report.py`、`gacha_probability.py` | 统计与参考分布 |
| `apurl/analysis.py`、`analysis_charts.py`、`zoom_view.py` | 原生分析、图表和缩放 |
| `apurl/file_actions.py` | 定位文件、完整长图保存 |
| `apurl/importer.py`、`audit.py`、`audit_dialog.py` | JSON 适配和本地核验 |
| `apurl/characters.py`、`banners.py`、`resources.py`、`online_resources.py` | 角色规则与公共资料分发 |
| `apurl/software_update.py`、`software_update_ui.py`、`assets/update_app.ps1` | 软件检查、下载、确认安装及退出后替换／回退 |
| `apurl/gui.py`、`dialogs.py`、`cli.py` | 主窗口、对话框和命令行 |
| `scripts/` | 头像获取、资料发布、运行时图标工具 |
| `tests/` | 自动回归测试 |

### 命令行示例

```powershell
.\.venv\Scripts\python.exe run.py gui
.\.venv\Scripts\python.exe run.py gui --data D:\AP-Url-Data
.\.venv\Scripts\python.exe run.py capture --pool 弦定观测
.\.venv\Scripts\python.exe run.py capture --pool 弦定观测 --full-rescan
.\.venv\Scripts\python.exe run.py capture --dry-run --debug shots
.\.venv\Scripts\python.exe run.py parse screenshot.png --out out.json
.\.venv\Scripts\python.exe run.py report --in data/records.123456789.json --out data/report.html
.\.venv\Scripts\python.exe run.py state --uid 123456789
```

`--full-rescan` 是主动核验后的校准选项，不是解决所有差异的默认操作。离线解析单张截图不等于确认完整抽卡顺序。

## 已知限制

- OCR 和五星识别仍可能出错；程序优先拒绝有疑问的顺序，不应强行凑到某个总数。
- 尚未采到、已从游戏窗口过期且本地没有保存的记录，无法凭空恢复。
- 最早一段只能说明已保存历史范围内的消耗；缺少更早记录时不能证明真实第一次出金抽数。
- 纯 JSON 的时间、星级和顺序来自输入文件，不是游戏唯一记录 ID。
- 自动点击需要前台游戏；采集期间不要用鼠标操作其它窗口。
- 全屏、驱动、HDR、窗口遮挡或 UI 更新可能影响捕获和定位，异常时查看停止原因与逐页日志。

## 许可与素材

项目代码见 [MIT License](LICENSE)。独立发行版中的第三方组件保留各自许可，包内包含 `THIRD_PARTY_NOTICES.txt` 和 `licenses/`；其中 QFluentWidgets 使用 GPLv3，分发时还需遵循其许可并提供对应源码。角色图片与 Wiki 内容来自相应权利方，头像索引保留来源链接；代码许可不代表拥有这些图片的权利。

本工具用于查询自己的观测记录，不代替游戏官方历史。个人记录与导出的图片由用户自行保管。
