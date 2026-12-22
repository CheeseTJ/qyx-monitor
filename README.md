# qyx-monitor

青寓侠（租房小程序）水电表读数监控脚本。定时调用青寓侠接口读取水表/电表读数，记录历史并在低于阈值时推送提醒。

## 功能

- 定时轮询 `getDeviceListByRecharge` 接口，获取水表、电表当前读数
- 读数写入 `history.jsonl` 作为历史
- 低于阈值时告警（同一低值只告警一次，恢复后重置）
- 支持多种推送：Bark（iOS）、企业微信群机器人、Server酱；也可只打日志

## 文件

| 文件 | 说明 |
|---|---|
| `monitor.py` | 主脚本 |
| `config.json` | 配置文件（阈值、轮询间隔、推送） |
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
  "interval_seconds": 900,
  "thresholds": {
    "water": 2.0,
    "power": 10.0
  },
  "notify": {
    "type": "none",
    "server": "",
    "webhook": "",
    "sendkey_url": ""
  }
}
```

- `interval_seconds`：轮询间隔（秒），默认 900（15 分钟）
- `thresholds.water`：水表低于该读数（吨）告警，默认 2.0
- `thresholds.power`：电表低于该读数（度）告警，默认 10.0
- `notify.type`：
  - `none`：只打印日志
  - `bark`：填 `notify.server`，如 `https://api.day.app/你的key`
  - `wecom`：填 `notify.webhook`（企业微信群机器人 Webhook 地址）
  - `serverchan`：填 `notify.sendkey_url`

## 运行

```bash
# 单次执行
python monitor.py

# 常驻循环（按 config 的 interval_seconds 轮询）
python monitor.py --loop
```

也可用 Windows 任务计划程序定时执行 `python monitor.py`。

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
