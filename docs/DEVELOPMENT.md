# AP-Url 开发文档

当前发布版本：**0.1.2**。后续版本变更集中在发布步骤处理，不因单个修复自动递增版本号。

## 1. 架构与调用链

```text
GUI / CLI
   │
   ▼
Session：窗口与权限准备、UID、采集编排、状态与保存
   │
   ├── Walker：自动切池、翻页、停止原因、当前页重读
   ├── 手动抓图队列：稳定帧 → PNG 临时队列 → 消费完毕后保存
   │
   ▼
OcrEngine → parser/layout/dicts → Record/Page
   │
   ▼
draw_sequence / Store.apply：页行、序号、唯一结束点、历史保留
   │
   ▼
Store.save_pair：成对备份、事务恢复、records/state 一致性
   │
   ▼
report.build_stats → AnalysisPage / PNG 长图
```

GUI 和 CLI 的 `capture` 已统一调用 `Session`。`Walker` 只负责底层自动翻页状态机；`cmd_parse` 是明确的离线图片解析入口，不伪装成自动采集。

`Session` 同时通过 `scan_results.ScanEvidence` 融合同页证据并尝试历史属性补缺。无法安全提交的卡池保存为独立结果视图，`report.build_stats` 与 `AnalysisPage` 可展示该视图，不要求先写入正式 records。

## 2. 目录与模块职责

```text
apurl/
├─ gui.py                 主窗口、页面装配、采集工作线程、UID 对话框调度
├─ session.py             GUI/CLI 共用采集应用服务
├─ walker.py              自动切池、页码推进、失败停止与原地重读
├─ capture.py             窗口、权限、前台、模拟输入
├─ screen.py              DXGI/MSS 截图通道
├─ ocr.py                 RapidOCR 与单行识别、置信度
├─ layout.py              面板/表头/行列定位、字段框与背景采样
├─ parser.py              UID、时间、页码、记录解析和字段级校正
├─ dicts.py               卡池/物品词典、保守名称纠错、目录星级
├─ models.py              Record、Page 数据结构
├─ draw_sequence.py       位置连续性、唯一对齐、五星边界保护
├─ scan_results.py        本次结果、同页融合、历史补缺及可疑区间隔离
├─ data_layout.py         账号/模板/设置分目录与旧布局校验迁移
├─ storage_lock.py        读写恢复共用的进程间可重入目录锁
├─ store.py               档案合并、成对事务保存、备份与恢复
├─ importer.py            JSON 字段适配、预览、确认时重新合并
├─ audit.py               历史自检建议与确认修改
├─ audit_dialog.py        自检、预览和备份恢复界面
├─ report.py              统一统计模型，不再负责 HTML
├─ analysis.py            原生分析视图与完整 PNG 长图
├─ file_actions.py        文件定位与分段 PNG 渲染
├─ banners.py             角色分类、历史 UP 与统计策略
├─ characters.py          公共角色目录与 Wiki 元数据
├─ dialogs.py             UID、JSON 导入、角色管理对话框
├─ resources.py           公共资料包导入导出
├─ online_resources.py    GitHub 公共资料清单、下载与校验
├─ software_update.py     Release 检查、EXE 下载和更新准备
├─ software_update_ui.py  软件更新界面
├─ packaged_startup.py    独立版启动失败诊断与 --self-test
├─ gacha_probability.py   公示概率与统计参考模型
├─ runlog.py              文本日志、逐页 JSONL 与诊断导出
├─ window_state.py        窗口位置与状态
├─ paths.py               开发／打包资源路径
└─ cli.py                 命令行入口
```

测试位于 `tests/`；发行构建位于 `packaging/`、`scripts/` 和根目录构建脚本。`docs/gpt/` 是历史开发对话归档，不是当前规则的优先来源。

## 3. 不可破坏的数据规则

1. 抽卡是一串有先后的位置，名称纠错不能增加、删除或移动位置。
2. 增量结构对齐只看「时间＋是否五星」，普通三／四星差异不是新记录。
3. 页行不连续时不建立确定抽卡顺序；日期或星级属性异常不丢弃位置，出金间隔只使用连续位置和可靠五星边界，正式历史合并另需有效时间及唯一结束点对齐。
4. 本地总数可以大于 180 天窗口；窗口条数不是删除旧历史的依据。
5. 已确认历史、JSON 手动新增与窗口外旧序号必须保留。
6. 所有经过保存入口的修改先备份；records/state 的逻辑修改必须调用 `save_pair()`。
7. UID 识别失败不能回退到共享 `records.json`。
8. 公共资源更新不能包含或覆盖个人档案、日志、个人规则和 UP 期次。

## 4. OCR 校验实现

- `normalize_time()` 同时检查格式和真实日期，拒绝不存在的月、日、时、分。
- `layout.group_rows()` 保留每个字段的边框和最低 OCR 置信度；名称缺失但时间存在的行不丢弃。`text_row_centers()` 从像素文字投影独立检查末页行数。
- `parser` 对异常字段执行原图、2倍放大、CLAHE增强的单行识别，不点击、不翻页；漏检行需名称及真实日期共同确认，非末页缺行保留五个未知位置，不把其余行前移。
- `Dictionary.item_stars()` 提供目录中的固定三／四／五星，用于校正明显文字错误。
- 确认星级仅允许 3/4/5；非法值先字段重读，仍不能确认保留为未知0。文字与目录在是否五星上冲突时必须重读复核或获得金色证据，不能只凭目录改变五星边界。
- 使用文字星级、金色背景和目录交叉核验；五星证据冲突时必须复核，完全没有有效星级证据时设置 `rarity_unverified`。
- 自动模式对当前页最多再进行两次新帧识别，属性仍异常则继续后续页面。页码缺失、跳页、点击后不翻页或面板消失时停止当前卡池的点击，不盲目跳过；其他卡池继续。
- 三／四星属性校正不改变 `draw_index` 和五星边界。

置信度目前用于诊断和后续样本校准，不用一个未经验证的固定阈值冒充所有环境的通用标准。真实截图样本足够后，再按分辨率／字段确定阈值。

## 5. records/state 事务模型

日常文件为 `data/user/<UID>/records.json` 与同目录 `state.json`，备份在该账号的 `backups/`。`data_layout.py` 在启动时兼容迁移旧平铺档案；先完成旧布局事务，再通过校验过的整个账号预备目录原子发布，保留迁移快照，最后清理旧副本。中断后可以继续迁移，新旧内容冲突则停下保留现场。成对保存时：

1. 两边写入相同 `storage_revision`。
   读取、保存和启动恢复共用 `data/.store.lock` 进程间锁；内存中的档案还保留读取时的文件指纹，拒绝过期快照覆盖后续修改。该指纹不写入 JSON。
2. 在 `data/.transactions/<随机ID>/` 写完整的新 records/state 和 `meta.json`，记录旧／新 SHA-256。
3. 写盘 flush + fsync 后，备份旧 records/state，再更新事务中的备份位置。
4. 复核当前文件及备份仍匹配旧哈希，再依次原子替换 records、state，并重新校验正式文件。
5. 成功后删除事务；失败后先核对恢复结果，不盲目重放写入。

启动恢复：

- 两边都是旧哈希：保留旧版本，清理未提交事务。
- 两边都是新哈希：确认新提交已经完成。
- records 新、state 旧：优先用事务中完整的新 state 完成提交；无法完成时才按同组备份回滚。
- 当前内容不属于任何已知组合：可能有人工修改，保留事务并报错，不自动覆盖。

新事务清单包含 `layout=2`；没有该字段的旧清单按旧平铺路径完成恢复，避免恢复到错误位置。模板放在 `data/templates/`，个人设置在 `data/settings/`；公共资源包内部仍使用原来的文件名，兼容旧客户端。

`scan_results.ScanEvidence` 按卡池/页码融合多次读取，可靠五星证据冲突不按首次结果算数；`repair_from_archive()` 只在唯一位置对齐时用旧属性补缺，新增区间不能套用旧星级。确认档案仍以卡池为提交单位；无法安全合并的卡池保留旧 records，而本次所有有位置证据的结果另存到 `user/<UID>/scans/latest.json`，界面默认展示该结果，可切换历史。JSON 包含 schema/version、扫描完整性及正式 records 哈希；正式档案改变后旧结果视图失效，损坏视图回退正式档案。前次待确认视图原子写入前备份到 `scans/history/`，它不属于 records/state 事务，也不会作为可信历史自动导入。诊断原图仍在 `data/debug/rejected/`，人工样本在 `data/ocr-samples/raw/`。

统计对未知星级计入位置而不计入已确认三/四/五星；只有跨越未知星级的出金区间待确认，后续安全间隔独立计算。缺页时不能给已读条目编号为完整序列，首次出金也不能从截断的180天窗口起点倒推；未扫的卡池或已成功增量合并的卡池展示完整正式历史。

`save()` 的兼容入口也会更新 state、数量与成对修订号。`save_state()` 仅保留给单独诊断状态等旧入口；改变抽卡档案的业务流程禁止使用「先 save、后 save_state」的旧写法。已使用修订号的档案缺少 state、修订号不一致或 state 损坏都会报错，不能当成空状态继续。两边都没有修订号的旧格式仍可读取。

界面恢复备份使用单独的 `restore_pair()`：先验证所选备份的 UID、结构和配对修订号，再原样备份当前文件；当前文件损坏不妨碍显式恢复。预览后当前 records 或 state 改变时，需要重新预览。带修订号的备份必须同时有对应 state，不能拿另一批 state 凑成一对。

目录锁约束本工具的多个线程/进程；哈希复核补充检测其他编辑器的改动。它不意味着可以与不遵守锁的第三方程序无条件同时编辑同一个 JSON。发现外部修改时应停止写入并核验保留下来的事务。

## 6. 测试与静态检查

在项目根目录使用 Python 3.12（依赖检查建议在本项目 `.venv` 中执行；全局 Python 可能报告其他无关软件的包冲突）：

```powershell
py -3.12 -m unittest discover -s tests -q
py -3.12 -m compileall -q apurl scripts tests
py -3.12 -m pip check
git diff --check
```

测试主要使用模拟窗口、输入、OCR、网络和离屏 Qt，不操作真实游戏。独立发行版另有 `独立版.exe --self-test <输出JSON路径>`，检查包内资源、真实 OCR 模型推理、三种分析视图和完整长图、备份和更新对话框，以及本次识别结果、设置分组间距、旧目录迁移；模拟更新替换／回滚由自动测试单独覆盖。例如：

```powershell
$release = Get-ChildItem .\release-artifacts\AP-Url-v*-windows-x64-*.exe | Sort-Object LastWriteTime -Descending | Select-Object -First 1
& $release.FullName --self-test .\docs\gpt\temp\bundle-self-test.json
```

故障注入测试覆盖 records 替换前后中断、成对恢复、state 损坏、事务期间外部修改、线程/进程锁、过期快照拒绝及损坏当前文件的备份恢复。修改存储后必须运行这些测试，不能只检查正常保存。

对话中产生的本机审查报告、复现结果及临时截图统一放入 `docs/gpt/temp/`，已被 Git 忽略，作者可自行查看或删除。

## 7. 真实显示环境验收

Actions 不能连接你的游戏，也不能证明所有显卡、DPI、HDR 和分辨率兼容。本机验收分两层：

- **每次采集相关修改后**：当前常用的 1920×1080 环境，核对 UID、页码、行数、五星位置和 F9 收尾。
- **发布前抽样**：1280×720 窗口、另一组本机支持的分辨率／DPI；只有实际使用全屏和 HDR 时才加入对应组合。

每组至少保留一个普通中间页、末页和五星页的预期结果。脱敏截图可作为 golden OCR 样本；静态缩放只能作补充，不能写成真实环境已经通过。

## 8. GitHub Actions 与 GitHub Desktop

`.github/workflows/ci.yml` 在 push 到 main、Pull Request 或手动触发时，由 GitHub 的干净 Windows 环境安装依赖并运行测试、编译检查和 `pip check`。

它验证的是源码及自动测试能否在另一台干净环境运行，**不验证真实游戏画面**。继续使用 GitHub Desktop 提交即可；Actions 不自动提交、改版本、发布 EXE 或上传个人数据。

## 9. 构建与发布

### 首次准备与独立版构建

建议创建专用 Python 3.12 x64 构建环境，避免把全局 Python 的无关依赖带入发行版：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\build_release.ps1 -Python .\.venv\Scripts\python.exe
```

后续构建可复用环境；依赖清单改变时先再次安装构建依赖。构建产物在 `release-artifacts/`，文件名带版本、Windows x64 和北京时间戳。普通用户只需要 EXE，不需要源码、runtime 或 build 文件夹。构建只使用 `public-data/manifest.json` 指向且通过校验的公共资源包，不从作者个人 records/settings/debug 目录打包。

同时生成的 `.sha256` 是可选发布附件。更新器也支持 GitHub Release API 提供的 `sha256:` digest；至少需要一种有效摘要，两者都缺失则无法在工具内安装更新。无需手动再打源码 ZIP，GitHub 会为已发布标签提供 Source code；可选的 `-SourceZip` 仅用于额外快照。

### 首次发布与后续版本

1. 完整测试、编译检查、本机采集验收。
2. 本轮统一为 0.1.2；以后在 `apurl/__init__.py`、`pyproject.toml` 同时更新版本，并同步 README 当前版本、开发文档、CHANGELOG 和构建 spec 的备用版本。不要把零散修复过程追加到 README。
3. 更新正式文档与 Release 文案，构建并运行独立版 `--self-test`。受限环境不能启动请求管理员权限的单文件 EXE 时，可设置 `APURL_BUILD_VALIDATION=1` 构建同一 spec 的普通权限目录版验证依赖和功能，同时检查发行 EXE 的内嵌文件与管理员清单；这不等于已完成真实单文件启动验收。
4. 检查 GitHub Desktop 待提交内容，排除用户记录、截图样本、日志、备份和构建产物。提交源码并推送 main，确认 Windows CI 通过。
5. 首次创建新版本时，在 GitHub Releases 选择刚推送的提交，创建对应 `vX.Y.Z` 标签，填写发布说明并上传带时间戳的 EXE；校验文件可一并上传，然后发布。Source code 来自这个标签的提交，因此必须包含用于构建的最新源码。
6. 后续发布使用更高版本号和新标签。工具内只提示高于本机的正式版本；替换同一版本号的附件不会让已安装该版本的用户收到升级提示。若已有公开 v0.1.2，不应把后续修改继续冒充自动升级的 v0.1.2，先确定新的正式版本号再构建发布。

### 开发小启动器与 runtime

根目录 `AP-Url.exe` 是由 `launcher.cs` 编译的小启动器，不包含 Python/Qt。修改启动器代码、图标或管理员清单后执行 `build_launcher.ps1`；仅修改 Python 源码通常无需重编译它。

`make_runtime.ps1` 为本机建立 `runtime/AP-Url.exe`（重命名的 Python GUI 解释器）、必要 DLL 及指向本机 Python 标准库/依赖的路径文件。先安装运行依赖；Python 安装目录变化时重建 runtime。它与根目录小启动器配合使用，不是可移植发行版。普通用户直接使用独立版，作者不要上传 runtime、个人解释器路径或 build 缓存。

### 公共资料维护与用户同步

作者在「设置 → 统计口径 → 角色分类与 UP 规则」同步 Wiki 后微调并保存，再按需要抓取列表头像及生成公共包：

```powershell
.\.venv\Scripts\python.exe scripts/fetch_avatars.py
.\.venv\Scripts\python.exe scripts/publish_data.py
```

检查并同时提交 `public-data/manifest.json` 及其指向的内容哈希 ZIP，推送 main。不要把个人 `data/settings/`、UID、记录或历史 UP 期次当公共资源提交；发布脚本只导出词典、公共角色默认分类和头像。用户点击「设置 → 更新同步 → 从 GitHub 更新公共资料」的「更新数据」即可同步，个人自定义规则保留。仅更新资料无需发布新 EXE；下次构建 EXE 会内置当前公共包。

### 构建后清理

通过自检并保留最终 EXE 后，可删除 `build/pyinstaller-release/`、`build/release-seed/`、`build/resource-validation/`、目录验证版、旧发行 EXE/校验文件和 `__pycache__/`；这些都可重建。若本机安装的 PyInstaller hooks 不完整，保留 `build/build-tools/` 供下次构建回退使用。保留源码构建脚本、packaging spec、公共资源包及最新 EXE。审查报告、自检 JSON 和日志放 `docs/gpt/temp/`，由作者自行清理；用户 data、历史备份及训练截图不属于构建垃圾。

当前不引入 Authenticode。SHA-256 用于下载完整性及更新前后核验，不把它宣传为发布者身份认证。
