"""BT admin session or a native API request authenticated by the panel."""
import importlib.util
import json
import re
import time
from pathlib import Path

PLUGIN = Path("/www/server/panel/plugin/rustsite")


class rustsite_main:
    def _check(self, *args, **kwargs):
        # Deliberately disable BT's separate, sessionless plugin routes.
        return False

    def manage(self, args):
        from flask import g, request, session
        import public
        route = {"action": "a", "name": "rustsite", "s": "manage"}
        if (request.method != "POST" or request.path != "/plugin"
                or any(request.args.getlist(k) != [v] for k, v in route.items())):
            return {"status": False, "msg": "请使用 Rust 站点管理的 POST 接口。"}

        # BT 13 common.check_login sets this request-local flag only after get_sk
        # validates the API switch, source IP and signature. Never infer it from input.
        api = getattr(g, "api_request", False) is True
        if api:
            stamp = request.form.get("request_time", "")
            if (session.get("api_request_tip") is not True or getattr(g, "is_aes", False)
                    or "login" in session or "client_bind_token" in request.values
                    or any(len(request.form.getlist(k)) != 1 or k in request.args
                           for k in ("request_time", "request_token"))
                    or not request.form.get("request_token")
                    or not re.fullmatch("[0-9]{10}", stamp) or abs(time.time() - int(stamp)) > 300):
                return {"status": False, "msg": "宝塔 API 认证无效或请求已过期，请检查签名与服务器时间。"}
        elif (not session.get("login") or str(session.get("uid")) != "1"
              or not request.headers.get("x-http-token")
              or request.headers["x-http-token"] != public.get_csrf_sess_html_token_value()):
            return {"status": False, "msg": "请使用宝塔主账号登录或通过宝塔 API 签名调用。"}
        try:
            parts = request.files.getlist("options")
            texts = request.form.getlist("options")
            if len(parts) + len(texts) != 1 or len(request.files.getlist("chunk")) > 1:
                raise ValueError()
            if parts:
                raw = parts[0].read(131073)
            elif api:
                raw = texts[0].encode("utf-8")
            else:
                raise ValueError()
            if len(raw) > 131072:
                raise ValueError()
            fields = json.loads(raw.decode("utf-8"))
            if not isinstance(fields, dict):
                raise ValueError()
            if texts and (fields.get("env") or fields.get("key") or "adminPassword" in fields or fields.get("op") in ("appInstall", "appUpdate")):
                return {"status": False, "msg": "密码、环境变量和证书私钥请通过 multipart 的 options 文件提交，避免表单日志记录。"}
        except (ValueError, RecursionError):
            return {"status": False, "msg": "请提交唯一的 options JSON 对象，大小不超过 128 KiB。"}

        spec = importlib.util.spec_from_file_location("bt_rustsite_manager", str(PLUGIN / "manager.py"))
        manager = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(manager)
        try:
            data = manager.Manager(manager.Baota(public)).dispatch(fields, request.files.get("chunk"))
            return {"status": True, "msg": "操作成功", "data": data}
        except manager.Problem as exc:
            return {"status": False, "msg": str(exc)}
        except Exception as exc:
            # No tracebacks, payloads, paths supplied by the user or app output in panel logs.
            public.WriteLog("Rust 站点", "操作未完成（%s）" % type(exc).__name__)
            return {"status": False, "msg": "操作未完成，请检查磁盘、面板权限和系统服务后刷新。"}
