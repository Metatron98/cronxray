# Changelog

## 0.1.0 — 2027-01-01

首个版本：

- `cronxray check`：检查用户 crontab、`/etc/crontab`、`/etc/cron.d/*` 和 systemd `.timer`
- 13 条 crontab 规则（CRON001–CRON016）与 5 条 systemd timer 规则（TIMER001–TIMER005）
- `cronxray explain`：中/英文解释 cron 表达式并预览接下来几次运行时间
- 输出格式：`text`、`json`、`sarif`
- `--fail-on`、`--ignore`、`--no-file-check`、`--lang` 等 CI 友好参数
- 零第三方依赖，Python 3.9+
