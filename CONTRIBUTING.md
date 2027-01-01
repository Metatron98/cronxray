# 贡献指南

感谢你愿意改进 cronxray！

## 本地开发

```bash
git clone https://github.com/Metatron98/cronxray.git
cd cronxray
python3 -m unittest discover -s tests -v
```

不需要安装任何第三方依赖。修改后请确保：

1. `python3 -m unittest discover -s tests` 全部通过；
2. 新规则附带测试（正向 + 反向用例）；
3. 新的规则 ID 在 `cronxray/rules.py` 的 `RULE_SEVERITY`、中英文 `MESSAGES` 和 `cronxray/render.py` 的 `RULE_TITLES` 中同步登记；
4. README 的规则表同步更新。

## 提交 Issue

- Bug：请附上最小可复现的 crontab / `.timer` 片段、cronxray 版本（`cronxray --version`）和期望行为。
- 新规则：请说明误报风险和真实的踩坑场景。

## 提交 PR

- 一次 PR 聚焦一件事，说明改了什么、为什么；
- 不要提交密钥、内网地址或真实主机名。

## 提交信息

使用简短的祈使句，例如 `Add CRON017: warn on ...` 或 `Fix percent detection in quoted args`。
