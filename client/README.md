# mica：命令行和 MCP 客户端

在电脑上用命令行，或者让本机的 AI 工具通过 MCP，**只读**查询工作记录系统。服务端规则见 `docs/RULES.md`「外部接口」。

- 只能查询，不能修改。看到的内容不超过密钥所属账号的权限。
- 人名、工号、电话、邮箱、IP 等由服务器去掉，同一个人总是同一个代号（`NAME_…`）。
- **查到的内容会交给你连接的 AI 工具。** 请只连接本机模型，或公司批准的服务。

## 准备

1. 系统运维人员在「系统设置 → 外部接口」打开开关（默认关）。
2. 在「角色权限 → AI」给需要的角色开「外部接口密钥」。公司业务管理员不用开。
3. 右上角姓名 →「我的接口密钥」→ 新建。密钥只显示一次。公司业务管理员也可以在「系统设置 → 外部接口」里建。
4. 电脑要能连到内网，并装过服务器的根证书（和浏览器打开系统时用的是同一个）。

Windows 程序在 GitHub Actions 的 MicaClient 运行结果里下载（`mica-windows`）。有 Python 3.11 以上的，也可以在本目录运行 `pip install .`。

## 命令行

```bash
mica login
```

```bash
mica tasks 轴承 --equipment P-101 --status open
```

| 命令 | 作用 |
|---|---|
| `mica status` | 能查什么、有哪些单位、密钥何时到期 |
| `mica tasks [词]` | 任务：`--equipment` `--team` `--status` `--kind` `--from` `--to` `--overdue` `--limit` |
| `mica equipment 设备` | 一台设备的故障和检修历史：`--days` |
| `mica on-duty` | 现在谁在岗；`--next` 下一个班 |
| `mica docs 词` | 在设备资料里搜索 |
| `mica spares 词` | 备件库存 |
| `mica logout` | 删除这台电脑上保存的密钥（密钥本身要到网页上撤销） |

都可以加 `--json`（原始数据）、`--lang zh|sr|en`、`--dept 编号`（单位）。

## 接到 AI 工具（MCP）

先运行过 `mica login`，再在 AI 工具的 MCP 设置里填（路径换成自己的）：

```json
{"mcpServers": {"mica": {"command": "C:\\Tools\\mica.exe", "args": ["mcp"]}}}
```

支持 stdio 方式 MCP 的工具都能用。模型要支持工具调用。

## 密钥和证书

- 密钥存在 Windows 凭据管理器，不写进设置文件。服务器地址、语言存在 `%APPDATA%\mica\config.json`。
- 没有凭据管理器的环境用环境变量 `MICA_TOKEN` 和 `MICA_SERVER`，两个要一起设。
- 证书默认用系统里装过的；也可以 `mica login --ca 根证书文件`。程序不提供关闭证书检查的选项。
- 不走系统代理。

## 开发

```bash
pip install -e .[dev]
```

```bash
python -m pytest -q
```
