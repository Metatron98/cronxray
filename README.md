# cronxray

> X-ray your cron jobs — 给定时任务拍张 X 光片。

`cronxray` 是一个零依赖的 Python 命令行工具，用来**体检 crontab 和 systemd timer**：

- 查语法和经典坑（未转义的 `%`、行尾注释、`MAILTO = ops` 的空格、日与星期的“或”语义……）
- 查隐患（没有重定向输出、相对路径依赖 cron 的 PATH、脚本不存在/不可执行、重复任务、整点惊群）
- 查“永远不会触发”的调度（比如 2 月 31 日）
- 用人类语言解释 cron 表达式，并预览接下来几次运行时间
- 支持文本 / JSON / SARIF 输出，方便接进 CI 或代码安全平台

```
$ cronxray check examples/messy.crontab --no-file-check

cronxray 0.1.0 · 检查 1 个文件

examples/messy.crontab  11 条发现
     3  ⚠ CRON008  环境变量 MAILTO 的等号两侧有空格，cron 会把整行当成命令执行
        提示: 改成 MAILTO=ops（等号两侧不要留空格）。
    14  ✖ CRON006  命令里有未转义的 %（第 39 个字符），cron 会把它当作换行/标准输入，其后的内容会被当成输入吃掉
        提示: 把 % 写成 \% ，或者把整段逻辑放进脚本里执行。
    17  ⚠ CRON007  命令行尾的「# …」不会被当作注释，而是会变成命令参数
        提示: 删掉行尾注释，或把逻辑写进脚本。
    20  ⚠ CRON016  「日」（13）与「周」（5）同时被限定：cron 按“或”匹配，满足其一就会触发，而不是同时满足
    23  ✖ CRON010  该调度永远不会触发（例如 2 月 31 日这样的日期组合）
    27  ⚠ CRON012  与第 26 行重复（调度、用户、命令都相同）
    33  ⚠ CRON003  3 个任务使用同一调度「0 0 * * *」（第 33, 34, 35 行），会在同一分钟集中启动
    38  ℹ CRON011  每分钟都会执行，确认是有意为之

汇总：2 个错误，8 个警告，1 条提示
```

（上面为节省篇幅删掉了几条重复的 CRON002 提示，实际输出会全部列出。）

## 安装

需要 Python 3.9+，没有任何第三方依赖。

```bash
# 推荐：pipx 隔离安装
pipx install git+https://github.com/Metatron98/cronxray.git

# 或者从源码
git clone https://github.com/Metatron98/cronxray.git
cd cronxray
pipx install .

# 不安装也可以直接跑
python3 -m cronxray check /path/to/crontab
```

## 用法

### 1. 体检定时任务：`cronxray check`

```bash
# 检查当前用户的 crontab（等价于 crontab -l | cronxray check -）
cronxray check

# 检查指定文件或目录（目录会扫描 crontab 文件和 *.timer）
cronxray check examples/messy.crontab
cronxray check /etc/cron.d /etc/systemd/system

# 检查系统级定时任务：/etc/crontab、/etc/cron.d/*、/etc/systemd/system/*.timer
cronxray check --system

# 从标准输入读取
crontab -l | cronxray check -

# 机器可读输出
cronxray check --format json  examples/messy.crontab
cronxray check --format sarif examples/messy.crontab

# 忽略某些规则 / 不让警告导致 CI 失败
cronxray check --ignore CRON011,CRON004 --fail-on warning
```

常用参数：

| 参数 | 说明 |
| --- | --- |
| `--system` | 检查 `/etc/crontab`、`/etc/cron.d/*`、`/etc/systemd/system/*.timer` |
| `--dialect auto\|user\|system` | crontab 格式。`user` = `分 时 日 月 周 命令`；`system` = `分 时 日 月 周 用户 命令`（默认按路径自动判断） |
| `--format text\|json\|sarif` | 输出格式（默认 `text`） |
| `--fail-on error\|warning\|info\|never` | 出现该级别及以上的发现时退出码为 1（默认 `error`） |
| `--ignore RULE[,RULE]` | 忽略指定规则，可重复 |
| `--no-file-check` | 不去本机检查命令里的路径是否存在、是否可执行（检查远程机器的 crontab 时用） |
| `--lang auto\|zh\|en` | 输出语言，默认跟随 `LANG`，认不出时用中文 |
| `--no-color` | 关闭颜色 |

退出码：`0` 未达到 `--fail-on` 阈值；`1` 达到阈值；`2` 参数或读取错误。

### 2. 解释表达式：`cronxray explain`

```bash
$ cronxray explain '*/15 9-17 * * 1-5' -n 3 --from 2027-01-01T11:07:00+08:00

表达式:  */15 9-17 * * 1-5
含义:    周一至周五，9 点至 17 点，每 15 分钟
接下来 3 次运行（UTC+08:00）:
  2027-01-01 11:15 (周五)
  2027-01-01 11:30 (周五)
  2027-01-01 11:45 (周五)
```

支持 `@yearly` / `@annually` / `@monthly` / `@weekly` / `@daily` / `@midnight` / `@hourly` 宏，支持 `--json` 输出。
`explain` 也会提醒“日与星期同时限定按或匹配”的语义，以及永远不触发的表达式。

### 3. 查看规则：`cronxray rules`

```bash
cronxray rules --lang zh
```

## 检查规则

### crontab

| 规则 | 级别 | 查什么 |
| --- | --- | --- |
| `CRON001` | 错误 | 无效的表达式 / 字段数不对 / 系统 crontab 缺用户列 |
| `CRON002` | 警告 | 命令没有重定向输出，也没有把 `MAILTO` 设为空 |
| `CRON003` | 警告 | 3 个及以上任务使用同一调度，会在同一分钟集中启动 |
| `CRON004` | 警告 | 命令不是绝对路径，依赖 cron 极简的 `PATH` |
| `CRON005` | 警告 | 命令引用的脚本在本机不存在 / 没有执行权限 |
| `CRON006` | 错误 | 命令里有未转义的 `%`（cron 会把它变成换行/输入） |
| `CRON007` | 警告 | 命令行尾的 `# 注释` 会变成命令参数 |
| `CRON008` | 警告 | 环境变量赋值等号两侧有空格（`MAILTO = ops`），cron 会把整行当命令 |
| `CRON009` | 警告 | 文件最后一行没有换行符，部分 cron 实现会忽略它 |
| `CRON010` | 错误 | 调度永远不会触发（如 2 月 31 日） |
| `CRON011` | 提示 | 每分钟执行的任务，确认是有意为之 |
| `CRON012` | 警告 | 重复的任务（调度、用户、命令完全相同） |
| `CRON016` | 警告 | 日与星期同时限定：cron 是“或”而不是“且” |

### systemd timer（`*.timer`）

| 规则 | 级别 | 查什么 |
| --- | --- | --- |
| `TIMER001` | 错误 | 没有任何触发条件（`OnCalendar` / `OnBootSec` / `OnUnitActiveSec`…） |
| `TIMER002` | 错误 | `OnCalendar` 表达式无效 |
| `TIMER003` | 警告 | 找不到对应的 `.service`（同目录、`/etc/systemd/system`、`/usr/lib/systemd/system`） |
| `TIMER004` | 警告 | 用了 `OnCalendar` 但没设 `Persistent=true`，宕机期间错过不补跑 |
| `TIMER005` | 提示 | 没有 `[Install] WantedBy=`，`systemctl enable` 不生效 |

## 在 CI 里使用

```yaml
# .github/workflows/cron-audit.yml
name: cron audit
on: [push, pull_request]

jobs:
  cronxray:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install .
      - run: cronxray check deploy/cron/ --fail-on warning
```

配合 `--format sarif` 可以把结果上传到你使用的代码扫描平台。

## 作为库使用

```python
from cronxray.parser import parse_crontab_text
from cronxray.rules import lint_cron_text, LintOptions

parsed = parse_crontab_text("*/5 * * * * /opt/job.sh\n", "crontab", dialect="user")
for finding in lint_cron_text(parsed, lang="zh", opts=LintOptions(check_files=False)):
    print(finding.line, finding.rule, finding.message)
```

## 已知边界

- `cronxray` 只做静态检查，不会执行任务，也不依赖本机 cron 服务。
- `@reboot` 条目只检查命令本身，不参与“下次运行时间”计算。
- 路径检查（`CRON005`）针对**运行 cronxray 的这台机器**；检查别的机器的 crontab 时加 `--no-file-check`。
- `OnCalendar` 做的是语法与范围校验，不是完整的 systemd 时间语义模拟。

## 开发

```bash
git clone https://github.com/Metatron98/cronxray.git
cd cronxray
python3 -m unittest discover -s tests -v
python3 -m cronxray check examples --no-file-check
```

欢迎提 Issue 和 PR，见 [CONTRIBUTING.md](CONTRIBUTING.md) 和 [CHANGELOG.md](CHANGELOG.md)。

## Roadmap

- [ ] 支持 `anacron` / `systemd-crontab-generator` 生成的 crontab 备注
- [ ] 估算任务运行时长，提示前后两个任务的“重叠风险”
- [ ] `--fix` 自动修复低风险问题（补齐换行、转义 `%`、规范 `MAILTO=""`）
- [ ] GitHub Action 封装
- [ ] 发布到 PyPI

## License

[MIT](LICENSE)

---

### English in one paragraph

`cronxray` is a zero-dependency Python CLI that lints crontab files and systemd `.timer` units — catching unescaped `%`, trailing `#` comments, spaced env assignments, missing redirects, relative commands, missing scripts, duplicates, thundering herds, never-firing schedules, and the classic day-of-month/day-of-week OR trap. It also explains cron expressions and previews the next run times, and outputs text, JSON or SARIF for CI. Install with `pipx install git+https://github.com/Metatron98/cronxray.git`, then run `cronxray check --system` or `cronxray explain '*/15 9-17 * * 1-5'`.
