# kmoe

[English](README_EN.md)

kxx.moe / kzz.moe / koz.moe / kxo.moe 漫画站点的命令行下载工具（基于 [holdjun/kmoe](https://github.com/holdjun/kmoe) 的 2026 兼容增强 Fork）。

## 功能

- 邮箱登录，Session 加密存储（支持 Lv 等级与 VIP 40G 额度准确识别）
- 搜索漫画，支持语言筛选
- 查看漫画详情和卷列表（兼容 2026 `/data_book.php` JSON 接口与旧版接口）
- 下载漫画（MOBI / EPUB），支持并发下载
- 本地库管理：查看、扫描、更新
- 无损 `.mobi` 转 `.cbz`（`kmoe mobi2cbz`，支持 Kindle `CRES` 高清原图与跳过缩略图，方便直接导入 Komga / Kavita）
- 多镜像自动故障转移（`kxx.moe` / `kzz.moe` / `koz.moe` / `kxo.moe`），原生兼容 `selectolax >= 1.0` 与 Windows TOML 路径

## 安装

通过 Skill 安装（AI 代你操作，推荐）：

```bash
npx skills install holdjun/kmoe --skill kmoe
```

手动安装（需要 Python 3.10+）：

```bash
uv tool install kmoe
# 或
pip install kmoe
```

从本 Fork 源码安装（需要 Python 3.10+）：

```bash
pip install git+https://github.com/beiqi7/kmoe.git
# 或克隆后安装
git clone https://github.com/beiqi7/kmoe.git
cd kmoe
uv sync
```

## 使用

### 登录

```bash
kmoe login -u your@email.com
kmoe status                            # 查看登录状态和配置
```

首次登录会引导配置下载目录、默认格式等参数。

### 搜索

```bash
kmoe search "龍珠"
kmoe search "SAKAMOTO" --lang jp --page 2
```

搜索结果显示每部漫画的 **Comic ID**（`ID` 列），后续操作需要用到。

### 查看详情

```bash
kmoe info 18488
```

显示漫画元数据、每卷的 Vol ID 及文件体积。

### 下载

```bash
kmoe download 18488                    # 下载全部卷
kmoe download 18488 -V 1001,1002      # 指定 Vol ID
kmoe download 18488 -f epub            # 指定格式
```

### 本地库

```bash
kmoe library                           # 查看本地库（含下载和本地扫描来源）
kmoe scan                              # 扫描本地文件，维护 library.json
kmoe update 18488                      # 更新漫画（下载新卷）
kmoe update --all                      # 更新所有已下载漫画
```

`scan` 纯本地运行，不联网。`update` 仅作用于通过 kmoe 下载的漫画。

### 无损 MOBI 转 CBZ（适配 Komga / Kavita）

```bash
kmoe mobi2cbz ./vol01.mobi             # 转换单卷
kmoe mobi2cbz ./manga_dir -o ./cbz     # 批量转换目录（保留原文件）
kmoe mobi2cbz ./manga_dir -r --overwrite
```

会自动按 HTML 页序无损抽图（零重编码）、优先提取 Kindle `CRES` 高清原图并跳过缩略图。

## 配置

配置文件位于 `~/.config/kmoe/config.toml`，登录时自动创建。

可配置项：下载目录、默认格式、首选镜像、并发数等。


## License

[MIT](LICENSE)
