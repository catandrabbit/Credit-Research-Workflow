# Credit Research Workflow

一个面向信用研究资料的 PDF 预处理工具包，用于在调用 MinerU 之前，先把评级报告、募集说明书、债券年报和财务报告整理成更小、更聚焦的待解析 PDF。

这个项目只负责“本地抽取与准备 MinerU 输入”，不负责生成最终信用报告，也不负责拼接 MinerU 解析结果。

## 适用场景

信用研究中常见资料通常有三类：

- 评级报告：页数较少，信息密度较高，通常全量送 MinerU。
- 募集说明书：页数较多，但只需要部分信用分析相关章节。
- 财务报告：重点在附注，很多 PDF 是扫描/图片型，需要先定位重点页。

本工具会按主体目录自动识别资料类型，并输出 MinerU 可直接解析的精简 PDF。

## 核心流程

```text
input company folders
  -> classify documents
  -> keep full rating reports/notices
  -> select useful prospectus pages
  -> select useful bond annual report pages
  -> locate financial statement notes
  -> export MinerU-ready PDFs
```

默认业务优先级：

```text
评级报告 -> 募集说明书 -> 债券年报 -> 财务报告附注
```

其中：

- 评级报告和评级公告全量保留。
- 募集说明书重点保留应收账款、其他应收款、有息债务、担保、受限资产、关联交易、经营业务等内容。
- 债券年报重点保留有息债务结构、资产受限、非经营性往来、对外担保和重大事项。
- 财报重点定位附注中的货币资金、应收账款、预付款项、其他应收款、有息债务、受限资产、担保、关联交易、营业收入等内容。

## 安装

建议使用 Python 3.10+。

基础依赖：

```powershell
python -m pip install -r requirements.txt
```

如果本机有 NVIDIA GPU，并希望加速扫描版财报 OCR，可安装 GPU 依赖：

```powershell
python -m pip install -r requirements-gpu.txt
```

GPU 不是必须的。程序默认会自动尝试 CUDA；如果不可用，会回退到 CPU。

## 输入目录

按主体分文件夹放置资料：

```text
test_input/
  某某公司/
    评级报告.pdf
    募集说明书.pdf
    年度财务报告.pdf
    债券年度报告.pdf
  另一家公司/
    ...
```

文件名不要求完全固定，脚本会根据文件名做轻量分类。

## 快速开始

在项目上级目录运行：

```powershell
python credit_research_workflow\scripts\prepare_mineru_inputs.py test_input --out-dir outputs_prepared --financial-mode auto
```

如果已经进入 `credit_research_workflow` 目录：

```powershell
python scripts\prepare_mineru_inputs.py ..\test_input --out-dir ..\outputs_prepared --financial-mode auto
```

只处理某一个主体：

```powershell
python scripts\prepare_mineru_inputs.py ..\test_input --out-dir ..\outputs_prepared --company "公司简称" --financial-mode auto
```

快速测试评级、募集和债券年报，跳过财报：

```powershell
python scripts\prepare_mineru_inputs.py ..\test_input --out-dir ..\outputs_prepared --financial-mode none
```

## 财报模式

`--financial-mode` 支持四种模式：

- `auto`：先按文本 PDF 定位财报附注；如果命中页数太少，自动改用扫描/OCR 定位。
- `text`：只使用文本型财报定位。
- `scanned`：只使用扫描/OCR 财报定位。
- `none`：跳过财报。

默认推荐：

```powershell
--financial-mode auto
```

## 输出目录

输出结构示例：

```text
outputs_prepared/
  prepare_manifest.json
  prepare_manifest.md
  某某公司/
    rating/
      mineru_inputs/
    prospectus/
      mineru_inputs/
    bond_annual/
      mineru_inputs/
    financial_text/
      mineru_inputs/
    financial_scanned/
      mineru_inputs/
```

其中：

- `mineru_inputs/` 下的 PDF 可直接提交给 MinerU。
- `prepare_manifest.md` 适合人工快速检查。
- `prepare_manifest.json` 适合后续程序读取。

## 调用 MinerU

不要把真实 token 写进源码。建议使用环境变量：

```powershell
$env:MINERU_TOKEN="your_token_here"
```

解析普通 PDF：

```powershell
python scripts\mineru_api_client.py "..\outputs_prepared\某某公司\prospectus\mineru_inputs\全部建议页.pdf" --out-dir "..\outputs_prepared\某某公司\prospectus\mineru_results"
```

解析扫描/图片型财报页时建议加 `--is-ocr`：

```powershell
python scripts\mineru_api_client.py "..\outputs_prepared\某某公司\financial_scanned\mineru_inputs\全部建议页.pdf" --is-ocr --out-dir "..\outputs_prepared\某某公司\financial_scanned\mineru_results"
```

MinerU 常见结果文件：

```text
full.md
*_content_list.json
*_content_list_v2.json
*_model.json
layout.json
images/
```

## 主要脚本

```text
scripts/
  prepare_mineru_inputs.py          # 推荐入口，按公司批量准备 MinerU 输入
  classify_documents.py             # 资料类型识别
  locate_credit_pages.py            # 募集说明书重点页定位
  locate_bond_annual_report.py      # 债券年报重点页定位
  locate_financial_notes.py         # 文本型财报附注定位
  locate_scanned_financial_notes.py # 扫描/图片型财报附注定位
  export_mineru_inputs.py           # 导出精简 PDF
  mineru_api_client.py              # MinerU API 调用与结果下载
```

`curate_rating_prospectus.py` 是早期手工脚本，不建议作为默认入口。

## 测试建议

先跑单主体快速测试：

```powershell
python scripts\prepare_mineru_inputs.py ..\test_input --out-dir ..\test_outputs_quick --company "公司简称" --financial-mode none
```

再跑单主体完整测试：

```powershell
python scripts\prepare_mineru_inputs.py ..\test_input --out-dir ..\test_outputs_full --company "公司简称" --financial-mode auto
```

最后检查：

- 是否生成 `prepare_manifest.md`。
- 各资料类型是否被正确分类。
- `mineru_inputs/` 是否有 PDF。
- 财报是否在 `auto` 模式下选择了合理路径。

## 安全与发布注意事项

请不要提交以下内容到公开仓库：

- 真实 MinerU token 或其他 API key。
- `.env` 文件。
- 原始 PDF 资料。
- MinerU 输出结果。
- 本地测试输出目录。

项目中的 `.env.example` 只有占位符，可安全提交。

`.gitignore` 已默认忽略常见敏感或大体积文件，例如：

```text
.env
outputs/
test_input/
sample_input/
packages/
*.pdf
*.zip
```

## Agent 说明

如果后续由 agent 维护或迁移本项目，请优先阅读：

```text
AGENTS.md
```

该文件包含更偏操作规程的说明，包括推荐入口、测试清单、脚本边界和迁移注意事项。
