# -*- coding: utf-8 -*-
"""
青寓侠水电监控脚本
- 定时调用 qyxapi 接口读取水电表读数
- 记录历史到 history.jsonl
- 读数低于阈值、token 即将过期、接口异常时通过内部邮件网关推送
"""
import base64
import html
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "config.json")
LOCAL_CONFIG_PATH = os.path.join(BASE, "config.local.json")
TOKEN_PATH = os.path.join(BASE, "token.txt")
HISTORY_PATH = os.path.join(BASE, "history.jsonl")
STATE_PATH = os.path.join(BASE, "state.json")

DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/144.0.0.0 Safari/537.36 MicroMessenger/7.0.20.1781(0x6700143B) "
              "NetType/WIFI MiniProgramEnv/Windows WindowsWechat/WMPF WindowsWechat(0x63090a13) "
              "UnifiedPCWindowsWechat(0xf2541c18) XWEB/25297")
API = "https://qyxapi.cnlocks.net/app/house/getDeviceListByRecharge?page=1&pageSize=10"


def deep_merge(base, override):
    """递归合并配置；列表和标量整体替换。"""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config():
    if not os.path.exists(CONFIG_PATH):
        raise SystemExit("缺少 config.json")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    # config.local.json 放收件人等私有配置，不入库
    if os.path.exists(LOCAL_CONFIG_PATH):
        with open(LOCAL_CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = deep_merge(cfg, json.load(f))
    return cfg


def load_state():
    if not os.path.exists(STATE_PATH):
        return {}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, STATE_PATH)


def load_token():
    if not os.path.exists(TOKEN_PATH):
        raise RuntimeError("缺少 token.txt，请先抓包获取 x-token 写入该文件")
    token = open(TOKEN_PATH, "r", encoding="utf-8").read().strip()
    if not token:
        raise RuntimeError("token.txt 为空，请重新写入 x-token")
    return token


def jwt_exp(token):
    """从 JWT 的 payload 中解出 exp（Unix 秒），非标准 token 返回 None。"""
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(part.encode("ascii")).decode("utf-8"))
        exp = payload.get("exp")
        return int(exp) if exp is not None else None
    except Exception:
        return None


def fetch_devices(token):
    req = urllib.request.Request(API, headers={
        "x-token": "Bearer " + token,
        "content-type": "application/x-www-form-urlencoded",
        "accept": "*/*",
        "xweb_xhr": "1",
        "user-agent": DEFAULT_UA,
        "referer": "https://servicewechat.com/wxf16bca3b29262ea9/57/page-frame.html",
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        raise RuntimeError("接口 HTTP %s: %s" % (e.code, detail[:200] or e.reason))
    except urllib.error.URLError as e:
        raise RuntimeError("接口连接失败: %s" % e.reason)
    except Exception as e:
        raise RuntimeError("接口请求异常: %s" % e)

    try:
        data = json.loads(raw)
    except ValueError:
        raise RuntimeError("接口返回非 JSON: %s" % raw[:200])
    if data.get("status") != 200:
        msg = data.get("message") or data.get("msg") or ""
        raise RuntimeError("接口返回异常: %s %s" % (data.get("status"), msg))
    info = data.get("info") or {}
    return info.get("data") or []


# ---------------------------------------------------------------- 邮件网关

def read_gateway_token(cfg):
    """按优先级取邮件网关 token：环境变量 > token_file > 明文 token。"""
    env_name = cfg.get("token_env") or "MAIL_API_TOKEN"
    v = os.environ.get(env_name, "").strip()
    if v:
        return v

    path = (cfg.get("token_file") or "").strip()
    if path:
        p = os.path.expanduser(path)
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return f.read().strip()
            except OSError as e:
                print("  [mail] 读取 token_file 失败：%s" % e, file=sys.stderr)
        else:
            print("  [mail] token_file 不存在：%s" % p, file=sys.stderr)

    return (cfg.get("token") or "").strip()


def notify_mail(cfg, subject, html_body):
    """通过内部邮件网关（Mail-api）发信。cfg 为 notify.mail 配置。"""
    cfg = cfg or {}
    if not cfg.get("enabled", True):
        print("  [mail] 已禁用，跳过")
        return False

    url = (cfg.get("url") or "").strip()
    to = [x for x in (cfg.get("to") or []) if x]
    if not url:
        print("  [mail] 未配置 url，跳过", file=sys.stderr)
        return False
    if not to:
        print("  [mail] 未配置收件人 to，跳过", file=sys.stderr)
        return False

    token = read_gateway_token(cfg)
    if not token:
        print("  [mail] 未取到 token（检查 token_file 或环境变量 %s）"
              % (cfg.get("token_env") or "MAIL_API_TOKEN"), file=sys.stderr)

    payload = json.dumps({
        "to": to,
        "subject": subject,
        "html": html_body,
        "from_name": cfg.get("from_name") or "水电监控",
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("Content-Type", "application/json; charset=utf-8")
    if token:
        req.add_header("Authorization", "Bearer " + token)

    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read().decode("utf-8", errors="replace")
            print("  [mail] 已发送 → %s  %s" % (", ".join(to), body.strip()[:120]))
            return True
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        print("  [mail] 失败 HTTP %s：%s" % (e.code, detail[:200] or e.reason), file=sys.stderr)
    except Exception as e:
        print("  [mail] 失败：%s" % e, file=sys.stderr)
    return False


def html_page(title, body_html):
    return (
        '<div style="font-family:-apple-system,BlinkMacSystemFont,sans-serif;'
        'max-width:640px;color:#111827">'
        '<h3 style="font-size:16px;margin:0 0 12px">%s</h3>'
        '%s'
        '</div>'
    ) % (html.escape(title), body_html)


# ---------------------------------------------------------------- 业务逻辑

def parse_readings(d):
    """读数兼容数字/字符串；缺失或非法返回 None，避免误判为 0 触发告警。"""
    v = d.get("readings")
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_device_type(d):
    v = d.get("device_type")
    try:
        return int(v)
    except (TypeError, ValueError):
        return v


def notify_mail_cfg(cfg):
    return cfg.get("notify", {}).get("mail", {})


def check_token_expiry(cfg, state, token, now):
    """token 剩余有效期不足时提醒，同一 token（同一 exp）只提醒一次。"""
    exp = jwt_exp(token)
    if exp is None:
        return
    warn_days = int(cfg.get("token_expiry_warn_days", 7))
    remain = exp - now
    if remain > warn_days * 86400:
        return
    if state.get("token_exp_warned") == exp:
        return

    expire_str = datetime.fromtimestamp(exp).strftime("%Y-%m-%d %H:%M:%S")
    if remain <= 0:
        title = "青寓侠 token 已过期"
        desc = "已于 %s 过期，脚本将无法读取水电表。请重新抓包获取 x-token 替换 token.txt。" % expire_str
    else:
        days = remain / 86400.0
        title = "青寓侠 token 即将过期（剩余 %.1f 天）" % days
        desc = "将于 %s 过期，请提前重新抓包获取 x-token 替换 token.txt。" % expire_str

    body = html_page(title, '<p style="font-size:14px;line-height:1.6">%s</p>' % html.escape(desc))
    print("[token] %s" % title)
    notify_mail(notify_mail_cfg(cfg), "【水电监控】⚠️ %s" % title, body)
    state["token_exp_warned"] = exp
    save_state(state)


def notify_low_readings(cfg, alerts, now_str):
    lines = []
    for name, readings, threshold in alerts:
        lines.append(
            "<li style=\"margin:6px 0\"><b>%s</b>：当前 <b>%.2f</b>，低于阈值 %.2f</li>"
            % (html.escape(str(name)), readings, threshold)
        )
    body = html_page(
        "水电余量不足",
        '<ul style="padding-left:20px;margin:0 0 12px;font-size:14px">%s</ul>'
        '<p style="font-size:12px;color:#6b7280">检测时间：%s</p>' % ("".join(lines), html.escape(now_str)),
    )
    notify_mail(notify_mail_cfg(cfg), "【水电监控】水电余量低提醒 - %s" % now_str[:10], body)


def notify_error(cfg, state, err, now):
    """接口/凭证异常告警，冷却期内不重复发送，避免每 15 分钟一封。"""
    cooldown = int(cfg.get("error_alert_cooldown_seconds", 6 * 3600))
    last = int(state.get("error_alert_ts", 0) or 0)
    if last and now - last < cooldown:
        print("[error] 冷却期内，跳过邮件告警", file=sys.stderr)
        return

    now_str = datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S")
    body = html_page(
        "监控接口异常",
        '<p style="font-size:14px;line-height:1.6">%s</p>'
        '<p style="font-size:12px;color:#6b7280">时间：%s</p>'
        % (html.escape(str(err)), html.escape(now_str)),
    )
    print("[error] %s" % err, file=sys.stderr)
    notify_mail(notify_mail_cfg(cfg), "【水电监控】⚠️ 接口异常 - %s" % now_str[:10], body)
    state["error_alert_ts"] = now
    save_state(state)


def fetch_with_retry(cfg, token):
    """接口偶尔抖动：最多尝试 fetch_max_attempts 次（默认 3），全失败才抛最后一次异常。"""
    attempts = max(1, int(cfg.get("fetch_max_attempts", 3)))
    delay = float(cfg.get("fetch_retry_delay_seconds", 5))
    last_err = None
    for i in range(1, attempts + 1):
        try:
            return fetch_devices(token)
        except Exception as e:
            last_err = e
            if i < attempts:
                print("[retry] 第 %d/%d 次读取失败：%s，%s 秒后重试" % (i, attempts, e, delay),
                      file=sys.stderr)
                time.sleep(delay)
            else:
                print("[retry] 第 %d/%d 次读取失败：%s，已尝试 %d 次" % (i, attempts, e, attempts),
                      file=sys.stderr)
    raise last_err


def run_once(cfg):
    now = int(time.time())
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    state = load_state()

    try:
        token = load_token()
        check_token_expiry(cfg, state, token, now)
        devices = fetch_with_retry(cfg, token)
    except Exception as e:
        notify_error(cfg, state, e, now)
        raise

    # 恢复正常，清掉错误告警冷却，下次再坏可立即提醒
    if state.get("error_alert_ts"):
        state.pop("error_alert_ts", None)
        save_state(state)

    record = {"ts": now, "time": now_str, "devices": []}
    alerts = []

    for d in devices:
        name = d.get("meter_name", "")
        readings = parse_readings(d)
        price = d.get("meter_price", "")
        device_type = parse_device_type(d)  # 1=水表 2=电表
        kind = "water" if device_type == 1 else ("power" if device_type == 2 else "other")
        record["devices"].append({
            "dm_id": d.get("dm_id"),
            "name": name,
            "kind": kind,
            "readings": readings,
            "price": price,
            "device_status": d.get("device_status"),
            "report_time": d.get("report_time_str") or d.get("report_time"),
        })

        threshold = cfg.get("thresholds", {}).get(kind)
        key = "alerted_%s" % d.get("dm_id")
        if readings is None:
            # 读数缺失/非法时不当作 0，避免误报低余量
            continue
        if threshold is not None and readings < float(threshold):
            if not state.get(key):
                alerts.append((name, readings, float(threshold)))
                state[key] = True
        else:
            state[key] = False

    with open(HISTORY_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    save_state(state)

    if alerts:
        notify_low_readings(cfg, alerts, now_str)

    summary = ", ".join(
        "%s=%s" % (x["name"], "%.2f" % x["readings"] if x["readings"] is not None else "-")
        for x in record["devices"]
    )
    print("[%s] %s" % (now_str, summary))
    return record


def main():
    cfg = load_config()
    if "--loop" in sys.argv:
        interval = int(cfg.get("interval_seconds", 900))
        while True:
            try:
                run_once(cfg)
            except Exception as e:
                print("[run error]", e, file=sys.stderr)
            time.sleep(interval)
    else:
        try:
            run_once(cfg)
        except Exception as e:
            print("[run error]", e, file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
