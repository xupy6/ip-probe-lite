# IP Probe Lite · 轻量访问来源统计

一条链接，一次访问，一份清楚的来源报告：IP、归属地、设备与网络概况。

**在线演示：<https://ip-lite.xupy.top>**（示例域名，部署时替换为你自己的）

<p>
  <img alt="FastAPI" src="https://img.shields.io/badge/Backend-FastAPI-009688?style=flat-square">
  <img alt="SQLite" src="https://img.shields.io/badge/Store-SQLite-003B57?style=flat-square">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-green?style=flat-square">
</p>

## 这是什么

生成一条统计链接 → 发给访客 → 对方打开后，你在后台用查询码看到：

- **IP 与归属地**：国家 / 省 / 市 / 运营商，四家免费库并发比对，国内库优先
- **设备信息**：设备类型、浏览器、操作系统、屏幕分辨率、语言、时区、网络类型、触摸支持
- **访问上下文**：时间、来源页（Referer）、User-Agent

访问页会**明确告知**访客记录了什么，不申请任何权限、不采集摄像头与定位、不写本地文件。

## 设计原则

1. **可见**：访问页直接写明采集范围，不做伪装；
2. **最小**：只取浏览器默认可读的信息，不触发权限弹窗；
3. **可删**：数据留在你自己的 SQLite 里，随时可清空；
4. **无第三方**：不接入统计 SDK，不上报任何数据到作者服务器。

## 架构

```text
浏览器 ──HTTPS──▶ Nginx ──▶ Uvicorn(FastAPI)
                              ├── SQLite（links / visits / ip_cache）
                              ├── ip-api / ip.sb / vore（归属地，缓存 24h）
                              └── UA 解析（设备 / 浏览器）
```

## 快速开始

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --host 127.0.0.1 --port 8060
```

打开 `http://127.0.0.1:8060`，勾选条款 → 生成链接 → 用查询码查看记录。

## 环境变量

| 变量 | 说明 | 默认 |
| --- | --- | --- |
| `IPPROBE_DB` | SQLite 路径 | `data/ipprobe.db` |
| `IPPROBE_BASE` | 对外访问域名（生成链接用） | `http://127.0.0.1:8060` |

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/links` | 生成链接（需 `accepted: true`） |
| GET | `/t/{token}` | 访客访问页，记录一次访问 |
| POST | `/api/t/{token}/info` | 采集免权限设备信息 |
| POST | `/api/lookup` | 用查询码查询（需 `accepted: true`） |

## 目录

```text
app.py              FastAPI：链接、访问记录、归属地、UA 解析
static/index.html   生成与查询页
static/app.js       前端逻辑
static/style.css    样式
TERMS.md            使用条款
```

## 部署

```nginx
server {
    server_name ip.example.com;
    location / {
        proxy_pass http://127.0.0.1:8060;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

```bash
certbot --nginx -d ip.example.com
```

## 合规使用

本项目只适合用于**你自己拥有或已获授权的站点**的访问统计。访问页已内置告知文案，请勿移除或隐藏。

完整条款见 [TERMS.md](TERMS.md)。违反条款造成的后果由使用者承担。

## License

MIT
