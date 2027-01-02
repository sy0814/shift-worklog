"""连接服务器：保存地址和密钥、发请求、把错误说清楚。命令行和 MCP 共用。"""

import json
import os
import ssl
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx

SERVICE = "mica-cli"
LANGS = ("zh", "sr", "en")
# 工具名 → 接口路径
PATHS = {"search_tasks": "tasks", "equipment_history": "equipment-history", "on_duty": "on-duty",
         "search_documents": "documents", "search_spares": "spares"}


class MicaError(Exception):
    pass


def config_path() -> Path:
    if os.environ.get("MICA_CONFIG"):
        return Path(os.environ["MICA_CONFIG"])
    base = os.environ.get("APPDATA") if sys.platform == "win32" else os.environ.get("XDG_CONFIG_HOME")
    return Path(base or Path.home() / ".config") / "mica" / "config.json"


def load_config() -> dict:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise MicaError(f"读不了设置文件 {config_path()}：{e}") from None
    return data if isinstance(data, dict) else {}


def save_config(data: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def check_server(url: str) -> str:
    """只接受 https（本机调试可以用 http），只留协议、主机和端口。"""
    parts = urlsplit(url if "://" in url else "https://" + url)
    local = parts.hostname in ("localhost", "127.0.0.1")
    if not parts.hostname or parts.username or parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise MicaError("服务器地址要写成 https://服务器地址")
    return f"{parts.scheme}://{parts.netloc}"


def _keyring():
    import keyring
    from keyring.errors import KeyringError

    return keyring, KeyringError


def save_token(server: str, token: str) -> None:
    keyring, error = _keyring()
    try:
        keyring.set_password(SERVICE, server, token)
    except error:
        raise MicaError("这台电脑没有可用的凭据管理器，密钥没有保存。可以改用环境变量 MICA_TOKEN。") from None


def delete_token(server: str) -> None:
    keyring, error = _keyring()
    try:
        if keyring.get_password(SERVICE, server) is not None:
            keyring.delete_password(SERVICE, server)
    except error:
        raise MicaError("凭据管理器打不开，密钥没有删掉。请稍后再试，或到网页上撤销这把密钥。") from None


def find_token(server: str) -> str:
    if os.environ.get("MICA_TOKEN"):
        return os.environ["MICA_TOKEN"].strip()
    keyring, error = _keyring()
    try:
        token = keyring.get_password(SERVICE, server)
    except error:
        token = None
    if not token:
        raise MicaError("还没有登录，先运行 mica login")
    return token


def _context(ca: str | None) -> ssl.SSLContext:
    """默认信任系统证书库（Windows 上装过服务器根证书就行）；也可以另外指定根证书。从不关闭证书检查。"""
    try:
        ctx = ssl.create_default_context()
        if ca:
            ctx.load_verify_locations(cafile=ca)
        return ctx
    except (OSError, ssl.SSLError) as e:
        raise MicaError(f"读不了根证书 {ca}：{e}") from None


_DETAILS = {
    "external api is off": "外部接口没有打开，请联系系统运维人员。",
    "names are hidden in this api": "这个接口隐去了人名，不能按人名、工号或账号搜索。",
    "invalid query": "参数不对，请检查日期、天数和条数。",
}


def _explain(r: httpx.Response) -> str:
    try:
        detail = r.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, str) and detail in _DETAILS:
        return _DETAILS[detail]
    if r.status_code == 401:
        return "密钥无效：可能已过期、被撤销，或者账号不再有权限。请在网页上新建一把，再运行 mica login。"
    if r.status_code == 403:
        return "没有权限：这把密钥没有开这项查询，或者你看不了这个单位。"
    if r.status_code == 429:
        return f"查得太频繁，请 {r.headers.get('Retry-After', '60')} 秒后再试。"
    if r.status_code == 422 and isinstance(detail, list) and detail:
        e = detail[0]
        return f"参数不对：{'.'.join(str(x) for x in e.get('loc', [])[1:])} {e.get('msg', '')}"
    return f"服务器返回 {r.status_code}" + (f"：{detail}" if isinstance(detail, str) else "")


class Api:
    def __init__(self, server: str, token: str, *, lang: str = "zh", dept: int | None = None, ca: str | None = None,
                 transport: httpx.BaseTransport | None = None):
        headers = {"Authorization": f"Bearer {token}"}
        if dept is not None:
            headers["X-Department"] = str(dept)
        self.lang = lang
        # trust_env=False：内网请求不走系统代理；不跟随跳转，密钥不会被带到别处
        self.http = httpx.Client(base_url=f"{server}/api/ext/v1/", headers=headers, timeout=60, trust_env=False,
                                 verify=_context(ca), transport=transport)

    @classmethod
    def from_config(cls, *, lang: str | None = None, dept: int | None = None) -> "Api":
        cfg = load_config()
        if os.environ.get("MICA_TOKEN") and not os.environ.get("MICA_SERVER"):
            # 不然会把这把密钥发给以前登录过的服务器
            raise MicaError("用环境变量 MICA_TOKEN 时，也要设置 MICA_SERVER。")
        server = os.environ.get("MICA_SERVER") or cfg.get("server")
        if not server:
            raise MicaError("还没有登录，先运行 mica login")
        server = check_server(server)
        if server != cfg.get("server"):
            cfg = {"lang": cfg.get("lang")}  # 单位和根证书是另一台服务器的
        return cls(server, find_token(server), lang=lang or cfg.get("lang") or "zh",
                   dept=dept if dept is not None else cfg.get("dept"), ca=os.environ.get("MICA_CA") or cfg.get("ca"))

    def _get(self, path: str, params: dict) -> dict:
        params = {k: v for k, v in params.items() if v is not None and v is not False and v != ""} | {"lang": self.lang}
        try:
            r = self.http.get(path, params=params)
        except httpx.ConnectError as e:
            if "CERTIFICATE_VERIFY_FAILED" in str(e):
                raise MicaError("不信任服务器的证书：先在这台电脑上安装服务器的根证书，"
                                "或者用 mica login --ca 指定根证书文件。") from None
            raise MicaError("连不上服务器，请检查地址和网络。") from None
        except httpx.HTTPError as e:
            raise MicaError(f"请求失败：{type(e).__name__}") from None
        if r.status_code != 200:
            raise MicaError(_explain(r))
        try:
            return r.json()
        except ValueError:
            raise MicaError("服务器的回答看不懂，请检查地址对不对。") from None

    def me(self) -> dict:
        return self._get("me", {})

    def query(self, tool: str, **params) -> dict:
        return self._get(PATHS[tool], params)["data"]
