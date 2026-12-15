# 轻工产品测试报告自动生成工作台 (SGS Report Generator Workbench)

面向轻工产品测试工程师的离线桌面级测试报告生成工作台（Windows 本地运行，默认端口 `8002`）。支持将纸质 Datasheet 上的测试记录通过可视化点选快速电子化，并基于原报告 XML 母版克隆引擎一键导出格式 100% 还原的 `.docx` 测试结果片段，直接复制粘贴进正式报告模板。

---

## 核心特性

- **Schema 驱动多标准架构**：内置美国自行车安全标准 `16 CFR 1512`（[schemas/cfr_1512.json](schemas/cfr_1512.json)），表单选项、99 行条款表结构与 20 条联动规则均由 JSON 配置驱动，后续扩展 ISO 4210、EN 15194 等标准无需重写核心引擎。
- **极速样品配置 & 实时英文预览**：
  - 对应 Datasheet 第 1 页（`Maximum saddle height`、`Wheels`、`Speed`、`Fork`、`Frame`、`Brakes`、`Reflectors`、`Others`）。
  - 无前刹时自动仅输出后刹；`Others` 全未选且留空时整行自动省略；右侧白纸卡片实时拼装 `Details of Sample Description:` 英文段落。
- **智能联动预填（方案 A）**：
  - 按最大鞍座高度（`≤ 635 mm` / `< 560 mm`）、单/多速、把立类型、碟刹/圈刹/倒刹、前轮快拆、侧反光片方案及反光片测试报告，自动将 79 项可判定条款预填为 `Pass`、`NA` 或 `See Note`。
  - 已手动确认的条款自动锁定，避免后续修改样品配置时误覆盖。
- **主判定与 `See Note` 自由叠加**：
  - 支持主判定（`Pass` / `Fail` / `NA` / `N/C` / `-`）与 `See Note` 独立叠加，导出为 `Pass (See Note)`、`Fail (See Note)` 或单独 `See Note`。
  - 支持将图稿（Artwork）拆分为 **说明书 (`instructions`) / 标签 (`labels`) / 包装 (`package`)** 独立勾选，动态生成表底 `Note:`。
- **母版克隆式 Word 导出**：
  - 基于 `lxml` 直接克隆提取自参考报告的 XML 母版（[templates/cfr_1512_master.docx](templates/cfr_1512_master.docx)），100% 保留 `Arial Unicode MS` 10pt、精确列宽（`1448 / 5881 / 2300 dxa`）、表头灰底（`#D3D3D3`）与边框线宽。
- **100% 离线自包含 & 历史草稿复用**：
  - 零 Node.js 构建，Vue 3 与 Tailwind 本地化打包于 `static/vendor/`；SQLite (`data/report_workbench.db`) 自动保存草稿并支持一键复制配置新建。
  - 提供基于 `scroll-world` 的实验室流程导览页（`/`）与主工作台（`/workbench`），支持暗黑/浅色双主题切换。

---

## 一键启动（Windows）

双击根目录的 `start.bat` 即可自动创建独立 `venv`、安装依赖、启动 `127.0.0.1:8002` 并自动打开浏览器。

### 手动运行与测试

```powershell
cd report-generator-workbench
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m pytest -v
.\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

---

## 目录结构

```text
report-generator-workbench/
├── app/
│   ├── db.py               # SQLite 历史记录与草稿持久化
│   ├── docx_exporter.py    # lxml 母版克隆式 .docx 导出引擎
│   ├── engine.py           # 英文拼装、智能联动规则、Note 生成器
│   ├── main.py             # FastAPI 接口与静态路由 (8002)
│   └── schema_loader.py    # 多标准 Schema 加载与缓存
├── schemas/
│   └── cfr_1512.json       # 16 CFR 1512 表单、99 行条款与联动规则
├── templates/
│   └── cfr_1512_master.docx # 纯净 XML 母版
├── scripts/
│   └── extract_master.py   # 参考报告 XML 母版提取脚本
├── static/
│   ├── index.html          # 工作台主界面 (/workbench)
│   ├── launch.html         # scroll-world 导览启动页 (/)
│   ├── app.js              # Vue 3 前端逻辑
│   ├── styles.css          # 双主题精密实验室样式系统
│   ├── launch/             # 导览页分镜图与帧锁镜头视频
│   └── vendor/             # 离线 Vue 3、Tailwind、scrub-engine.js
├── tests/                  # 后端单元测试与 API 集成测试
├── requirements.txt
├── VERSION
├── CHANGELOG.md
├── update_config.json
└── start.bat
```

---

## 如何在家发版（触发公司电脑一键热更新）

工作台内置**零 Git 依赖 ZIP 热更新引擎**，同事电脑无需安装 Git、无需配置 Token。你在家完成新功能或修复后，只需 3 步发版：

1. **修改版本号与更新日志**：
   - 将根目录 [VERSION](VERSION) 改为更高的语义化版本号（例如从 `2.0.0` 改为 `2.1.0`）。
   - 在 [CHANGELOG.md](CHANGELOG.md) 顶部补充本次更新说明。
2. **推送至 GitHub `main` 分支**：
   ```bash
   git add -A
   git commit -m "release: v2.1.0"
   git push origin main
   ```
3. **同事端一键更新**：
   - 公司电脑打开工作台 2 秒后会自动检测到新版本，顶栏版本号旁亮起“有新版本 v2.1.0”提示；点击后选择 **“一键更新并重启”** 即可自动完成源码增量覆盖、依赖同步与服务无感重启。
   - **数据安全保障**：更新过程绝对保护 `data/`（本地数据库、历史记录与 API Key）、`reference/`、`venv/`、`update_config.json`，且仅增量覆盖同名内置文件，**绝不会删除同事通过 AI 向导导入的自定义标准**。
