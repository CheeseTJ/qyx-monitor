# -*- coding: utf-8 -*-
"""
青寓侠水电监控脚本
- 定时调用 qyxapi 接口读取水电表读数
- 记录历史到 history.jsonl
- 读数低于阈值时通过 Bark / 企业微信机器人 / Server酱 推送（按 config 配置）
"""
import json
import os
import sys
import time
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "config.json")
TOKEN_PATH = os.path.join(BASE, "token.txt")
HISTORY_PATH = os.path.join(BASE, "history.jsonl")
STATE_PATH = os.path.join(BASE, "state.json")

DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/144.0.0.0 Safari/537.36 MicroMessenger/7.0.20.1781(0x6700143B) "
              "NetType/WIFI MiniProgramEnv/Windows WindowsWechat/WMPF WindowsWechat(0x63090a13) "
              "UnifiedPCWindowsWechat(0xf2541c18) XWEB/25297")
API = "https://qyxapi.cnlocks.net/app/house/getDeviceListByRecharge?page=1&pageSize=10"


def load_config():
    if not os.path.exists(CONFIG_PATH):
        raise SystemExit("缺少 config.json")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_token():
    if not os.path.exists(TOKEN_PATH):
        raise SystemExit("缺少 token.txt，请先抓包获取 x-token 写入该文件")
    return open(TOKEN_PATH, "r", encoding="utf-8").read().strip()


def fetch_devices(token):
    req = urllib.request.Request(API, headers={
        "x-token": "Bearer " + token,
        "content-type": "application/x-www-form-urlencoded",
        "accept": "*/*",
        "xweb_xhr": "1",
        "user-agent": DEFAULT_UA,
        "referer": "https://servicewechat.com/wxf16bca3b29262ea9/57/page-frame.html",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    if data.get("status") != 200:
        raise RuntimeError("接口返回异常: %s %s" % (data.get("status"), data.get("message")))
    return data.get("info", {}).get("data", []) or []


def notify(cfg, title, text):
    """推送。cfg['notify'] 支持类型: bark / wecom / serverchan / none"""
    n = cfg.get("notify", {})
    kind = n.get("type", "none")
    try:
        if kind == "bark":
            url = n["server"].rstrip("/") + "/" + urllib.parse.quote(title) + "/" + urllib.parse.quote(text)
            urllib.request.urlopen(url, timeout=10).read()
        elif kind == "wecom":
            payload = json.dumps({"msgtype": "text", "text": {"content": title + "\n" + text}}).encode("utf-8")
            import urllib.request as u
            req = u.Request(n["webhook"], data=payload, headers={"Content-Type": "application/json"})
            u.urlopen(req, timeout=10).read()
        elif kind == "serverchan":
            data = urllib.parse.urlencode({"title": title, "desp": text}).encode("utf-8")
            req = urllib.request.Request(n["sendkey_url"], data=data, method="POST")
            urllib.request.urlopen(req, timeout=10).read()
        elif kind == "none":
            print("[notify:off]", title, text)
    except Exception as e:
        print("[notify error]", kind, e, file=sys.stderr)


def run_once(cfg):
    token = load_token()
    devices = fetch_devices(token)
    now = int(time.time())
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    record = {"ts": now, "time": now_str, "devices": []}
    alerts = []

    state = {}
    if os.path.exists(STATE_PATH):
        try:
            state = json.load(open(STATE_PATH, "r", encoding="utf-8"))
        except Exception:
            state = {}

    for d in devices:
        name = d.get("meter_name", "")
        readings = float(d.get("readings") or 0)
        price = d.get("meter_price", "")
        device_type = d.get("device_type")  # 1=水表 2=电表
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
        if threshold is not None and readings < float(threshold):
            if not state.get(key):
                alerts.append((name, readings, threshold))
                state[key] = True
        else:
            state[key] = False

    with open(HISTORY_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)

    if alerts:
        lines = ["%s: 当前 %.2f，低于阈值 %.2f" % (n, r, t) for n, r, t in alerts]
        notify(cfg, "水电余量低提醒", "\n".join(lines))

    print("[%s] %s" % (now_str, ", ".join("%s=%.2f" % (x["name"], x["readings"]) for x in record["devices"])))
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
        run_once(cfg)


if __name__ == "__main__":
    main()
