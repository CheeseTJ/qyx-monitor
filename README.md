# qyx-monitor

青寓侠（租房小程序）水电表读数监控脚本。定时调用青寓侠接口读取水表/电表读数，记录历史并在低于阈值时推送提醒。

## 功能

- 定时轮询 `getDeviceListByRecharge` 接口，获取水表、电表当前读数
- 读数写入 `history.jsonl` 作为历史
- 低于阈值时告警（同一低值只告警一次，恢复后重置）
- token 即将过期（默认剩余 7 天内）或已过期时告警，同一 token 只提醒一次
- 接口/凭证异常时告警，默认 6 小时冷却期内不重复发信，恢复后自动重置
- 读取偶发失败自动重试，默认最多尝试 3 次（间隔 5 秒），全部失败才发异常邮件
- 告警统一走本机内部邮件网关（`scripts/Mail-api`，`127.0.0.1:8095`）

## 文件

| 文件 | 说明 |
|---|---|
| `monitor.py` | 主脚本 |
| `config.json` | 配置文件（阈值、轮询间隔、邮件网关） |
| `config.local.json` | 本地私有配置，覆盖 `config.json`（放收件人邮箱，**不入库**） |
| `token.txt` | 青寓侠登录 token（**不入库**，需自行放置） |
| `history.jsonl` | 每次抓取的读数历史（不入库） |
| `state.json` | 告警去重状态（不入库） |

## 准备 token

脚本需要 `x-token`（JWT，有效期 180 天）。获取方式：

1. 电脑端企业微信/微信打开「青寓侠」小程序并进入水电页面
2. 用抓包工具（mitmproxy / Charles / Fiddler）抓取 `qyxapi.cnlocks.net` 的请求
3. 复制请求头 `x-token` 中 `Bearer ` 后面的 JWT，保存到项目根目录 `token.txt`（只放 JWT 本身，不含 `Bearer`）

token 的 `exp` 字段可解出过期时间（约 180 天），到期后重新抓取一次替换即可。

### 关于 token 自动获取（调研结论）

登录流程是：`POST /app/user/wechatToLogin`，请求体 `{"code":"...","open_code":"..."}`，其中 `code`/`open_code` 是微信客户端 `wx.login` 生成的**一次性**凭证。因此 token 无法仅靠业务接口自动续期，必须拿到微信侧的登录 code。实测可行度从高到低：

1. **手动抓包（当前推荐）**：有效期 180 天，半年抓一次即可，成本最低。
2. **微信开发者工具 + miniprogram-automator**：官方自动化方案，`miniProgram.callWxMethod('wx.login')` 拿 code，但需要小程序有开发者权限/源码工程，青寓侠是第三方小程序，拿不到工程和权限，不可行。
3. **协议逆向类服务（YYB‑Go / wxcode 等）**：基于微信 mmtls 协议逆向，扫码登录后服务端复现 `wx.login` code 获取，可全自动。属第三方灰产工具，封号和合规风险高，不建议。
4. **Xposed/Frida 注入微信进程**：需 Root 环境，主动调用内部登录链路拿 code。华为纯血鸿蒙不可 Root，且风险高，不可行。
5. **模拟点击**：Auto.js 等定时点开小程序抓 `x-token`，纯血鸿蒙无障碍受限、易失效，性价比低。

结论：**180 天有效期下，手工抓一次最省心**；到期用同样方法重抓一次替换 `token.txt` 即可。

## 配置

`config.json`：

```json
{
  "interval_seconds": 3600,
  "fetch_max_attempts": 3,
  "fetch_retry_delay_seconds": 5,
  "thresholds": {
    "water": 1.0,
    "power": 20.0
  },
  "token_expiry_warn_days": 7,
  "error_alert_cooldown_seconds": 21600,
  "notify": {
    "mail": {
      "enabled": true,
      "url": "http://127.0.0.1:8095/internal/mail/send",
      "token_file": "~/server/secrets/mail/token",
      "token_env": "MAIL_API_TOKEN",
      "token": "",
      "to": [],
      "from_name": "水电监控"
    }
  }
}
```

- `interval_seconds`：轮询间隔（秒），默认 3600（1 小时）
- `fetch_max_attempts`：单次读取最多尝试次数，默认 3（含首次）；全部失败后才发接口异常邮件
- `fetch_retry_delay_seconds`：每次重试前的等待秒数，默认 5
- `thresholds.water`：水表低于该读数（吨）告警，默认 1.0
- `thresholds.power`：电表低于该读数（度）告警，默认 20.0
- `token_expiry_warn_days`：token 剩余有效期不足该天数（默认 7）时邮件提醒
- `error_alert_cooldown_seconds`：接口异常告警冷却时间（秒），默认 21600（6 小时）
- `notify.mail`：内部邮件网关配置
  - `url`：网关发信地址（Mail-api，监听 `127.0.0.1:8095`；public 模式下必须带 token，收件人需在网关白名单内，限流 5 封/分钟）
  - 网关 token 取值优先级：环境变量 `token_env` > `token_file` > 明文 `token`
  - `to`：收件人列表，**必须与网关白名单一致**；公开模板留空，实际值放 `config.local.json`

### 私有配置放 config.local.json

同目录建 `config.local.json`（已被 `.gitignore` 排除），内容会递归覆盖 `config.json`：

```json
{
  "notify": {
    "mail": {
      "to": ["你的邮箱@example.com"]
    }
  }
}
```

## 运行

```bash
# 单次执行
python monitor.py

# 常驻循环（按 config 的 interval_seconds 轮询）
python monitor.py --loop
```

## 接口说明

- 域名：`https://qyxapi.cnlocks.net`
- 认证：请求头 `x-token: Bearer <JWT>`
- 关键接口：`GET /app/house/getDeviceListByRecharge?page=1&pageSize=10`

返回的 `data` 数组中每个设备包含：
- `dm_id`：设备 ID
- `meter_name`：名称
- `device_type`：1=水表，2=电表
- `readings`：当前读数
- `meter_price`：单价
- `device_status`：1=开启
- `abnormal_usage`：异常用量阈值
- `power_threshold`：电量阈值
