"""RustSite application format 1. Pure validation, no imports from application code."""
import json
import re

MANAGER = "3.3.0"
SCHEMA = 1
VERSION = r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}"
APP_ID = r"[a-z][a-z0-9_-]{0,47}"
RESERVED = {"PORT", "HOST", "ADDR", "BIND_ADDR", "ROCKET_PORT", "ROCKET_ADDRESS", "DATA_DIR",
            "PATH", "HOME", "USER", "SHELL", "TMPDIR", "RUNTIME_DIRECTORY", "STATE_DIRECTORY"}


class Problem(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Problem(message)


def version(value):
    require(isinstance(value, str) and re.fullmatch(VERSION, value),
            "版本请使用三段数字，例如 1.2.0。")
    return tuple(map(int, value.split(".")))


def unique(items):
    obj = dict(items)
    require(len(obj) == len(items), "rustsite.json 中有重复字段。")
    return obj


def read(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 8192,
            "请在包的根目录提供不超过 8 KiB 的 rustsite.json。")
    try:
        meta = json.loads(path.read_text("utf8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Problem("发布说明 rustsite.json 格式有误。")
    require(isinstance(meta, dict) and set(meta) <= {"entry", "version", "health", "args", "app"}
            and isinstance(meta.get("entry"), str), "请检查 rustsite.json 的入口和字段。")
    if "app" in meta:
        meta["app"] = validate(meta)
    return meta


def label(value):
    require(isinstance(value, str) and value.strip() and len(value) <= 48 and value.isprintable(),
            "应用名和输入项标题须为 1 至 48 个可见字符。")
    return value


def validate(meta):
    app = meta["app"]
    require(isinstance(app, dict) and type(app.get("schema")) is int and app["schema"] == SCHEMA,
            "此应用的快捷安装规范不受支持。请检查管理器版本，不会自动更换管理器。")
    minimum = app.get("minManager", "3.0.0")
    require(version(minimum) <= version(MANAGER),
            "此应用要求管理器至少 %s，当前为 %s。请独立升级管理器，应用不会覆盖它。" % (minimum, MANAGER))
    require(set(app) <= {"schema", "id", "name", "minManager", "check", "access", "mysql",
                         "originEnv", "fields", "adminPath", "update"}, "应用清单含未知字段，请查阅快捷安装规范。")
    slug = app.get("id")
    require(isinstance(slug, str) and re.fullmatch(APP_ID, slug), "应用 ID 请以小写字母开头，仅用小写英文字母、数字、横线或下划线。")
    name = label(app.get("name", slug))
    version(meta.get("version"))
    require(meta["entry"] not in ("rustsite.json", "Cargo.toml", "Cargo.lock", "rustsite_main.py")
            and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,95}", meta["entry"]),
            "快捷安装的 entry 请填写包根目录的可执行文件名或 Cargo 二进制目标名。")
    mode = app.get("check", "http")
    access = app.get("access", "both" if mode == "http" else "internal")
    require(mode in ("http", "tcp", "worker") and access in ("website", "internal", "both")
            and (mode == "http" or access == "internal"), "仅 HTTP 程序可绑定域名。TCP 和后台进程请选 internal。")
    if "update" in app:
        policy = app["update"]
        require(isinstance(policy, dict) and set(policy) <= {"mode", "from", "drainSeconds"},
                "请检查 update 字段，仅支持 mode、from 和 drainSeconds。")
        strategy = policy.get("mode", "restart")
        require(strategy in ("restart", "smooth"), "update.mode 请选择 restart 或 smooth。")
        seconds = policy.get("drainSeconds", 60)
        require(type(seconds) is int and 5 <= seconds <= 600, "drainSeconds 请填 5 至 600 的整数。")
        if "from" in policy:
            version(policy["from"])
        if strategy == "smooth":
            require(mode == "http", "仅 HTTP 应用支持平滑更新。")
            require(version(minimum) >= (3, 3, 0), "平滑更新请将 minManager 设为 3.3.0 或更高。")
        app = dict(app, update=dict(policy, mode=strategy, drainSeconds=seconds))
    health = meta.get("health", "/")
    require(isinstance(health, str) and re.fullmatch(r"/[a-zA-Z0-9._~/-]{0,180}", health)
            and not health.startswith("//") and ".." not in health, "请检查 health 路径。")
    groups = set()

    def register(key):
        require(isinstance(key, str) and re.fullmatch("[A-Z][A-Z0-9_]{0,62}", key)
                and key not in RESERVED and not key.startswith(("LD_", "DYLD_", "SYSTEMD_", "LISTEN_"))
                and key not in groups, "应用变量名重复、无效或已由系统管理。")
        groups.add(key)

    if "originEnv" in app:
        require(mode == "http", "只有 HTTP 应用可声明 originEnv。")
        register(app["originEnv"])
    if "adminPath" in app:
        path = app["adminPath"]
        require(mode == "http" and isinstance(path, str) and re.fullmatch(r"/[a-zA-Z0-9._~/#-]{0,180}", path)
                and "//" not in path and ".." not in path, "adminPath 必须是站内路径。")
    if "mysql" in app:
        db = app["mysql"]
        require(isinstance(db, dict) and {"name", "user", "password"} <= set(db) <=
                {"host", "port", "name", "user", "password"}, "mysql 需要声明库名、账号和密码对应的变量名。")
        for key in db.values():
            register(key)
    fields = app.get("fields", [])
    require(isinstance(fields, list) and len(fields) <= 16, "表单最多支持 16 项。")
    for spec in fields:
        require(isinstance(spec, dict) and set(spec) <= {"env", "label", "type", "firstBoot"}
                and spec.get("type", "text") in ("text", "email", "password")
                and type(spec.get("firstBoot", False)) is bool, "请检查应用的表单字段类型。")
        register(spec.get("env"))
        label(spec.get("label"))
    return dict(app, name=name, access=access, check=mode, fields=fields, minManager=minimum)


def update_policy(release):
    policy = (release.get("app") or release).get("update")
    if policy and policy.get("mode") == "smooth":
        return dict(policy, drainSeconds=policy.get("drainSeconds", 60))


def can_overlap(a, b):
    old, new = a.get("app"), b.get("app")
    if not old and not new:
        return bool(update_policy(b))
    if not old or not new or old["id"] != new["id"]:
        return False
    left, right = update_policy(a), update_policy(b)
    if left and right:
        return True
    policy = left or right
    if not policy or "from" not in policy:
        return False
    higher, lower = (a, b) if left else (b, a)
    return version(policy["from"]) <= version(lower["version"]) < version(higher["version"])


def parameters(app, values, db):
    """Split user input into persistent and first-start values before allocating resources."""
    require(isinstance(values, dict) and set(values) == {s["env"] for s in app["fields"]},
            "请填写应用要求的全部参数，不要提交其他变量。")
    persistent, initial = {}, {}
    for field in app["fields"]:
        key, kind = field["env"], field.get("type", "text")
        v = values[key]
        require(isinstance(v, str) and v and v.isprintable() and v.strip() == v and len(v) <= 1024,
                "请检查必填参数，首尾不要留空格。")
        if kind == "email":
            require(len(v) <= 190 and re.fullmatch(r"[a-zA-Z0-9._+-]+@[a-zA-Z0-9-]+(?:[.][a-zA-Z0-9-]+)+", v),
                    "请填写有效的邮箱。")
        if kind == "password":
            require(len(v) >= 12 and len(v.encode()) <= 128, "密码至少 12 个字符，最多 128 字节。")
        (initial if field.get("firstBoot") else persistent)[key] = v
    if "mysql" in app:
        require(isinstance(db, dict) and (db == {"mode": "auto"} or
                (set(db) == {"mode", "name", "user", "password"} and db["mode"] == "existing"
                 and all(isinstance(db[k], str) for k in db)
                 and re.fullmatch(r"[a-zA-Z0-9_]{1,64}", db["name"])
                 and re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", db["user"]) and db["user"].lower() != "root"
                 and db["password"] and db["password"].isprintable() and len(db["password"]) <= 256)),
                "请选择自动建库或填写本机专用空库、非 root 账号和密码。")
    else:
        require(db is None, "此应用未声明数据库。")
    return persistent, initial


def upgrade(old, app, next_version, legacy=False):
    prior = old.get("app")
    if not prior:
        # Only the previous manager's marked records have a known application identity.
        require(legacy and app["id"] == "rustidc", "普通项目请使用原有发布方式，不能用应用包覆盖。")
    else:
        require(app["id"] == prior["id"], "应用 ID 不一致，禁止覆盖其他项目。")
        require(app.get("mysql") == prior.get("mysql") and app.get("originEnv") == prior.get("originEnv")
                and app["check"] == prior["check"], "数据库、地址变量或运行类型有变化，请按开发者的迁移说明处理。")
    require(version(next_version) > version(old["version"]), "仅接受更高的应用版本。如需恢复，请单独使用版本回退。")
    required = {f["env"] for f in app["fields"] if not f.get("firstBoot")}
    require(required.issubset(old["env"]), "新版需要额外变量，请先在运行设置里补齐。")
