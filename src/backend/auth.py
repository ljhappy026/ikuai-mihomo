"""管理台登录会话与代理多用户账号管理。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid

from settings import Store
from util import ValidationError, hash_password, require, valid_password, valid_username, verify_password

COOKIE_NAME = "mh_session"
SESSION_TTL = 12 * 3600


def make_token(secret: str) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": int(time.time()) + SESSION_TTL}, separators=(",", ":")).encode()
    ).decode().rstrip("=")
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def verify_token(secret: str, token: str) -> bool:
    try:
        payload, signature = token.split(".", 1)
    except (ValueError, AttributeError):
        return False
    expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        return False
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return int(data.get("exp", 0)) > time.time()
    except (ValueError, KeyError, TypeError):
        return False


class UserManager:
    def __init__(self, store: Store, config_applier):
        self.store = store
        self.apply_config = config_applier

    def list(self) -> list:
        """不向前端返回明文密码。"""
        return [
            {
                "id": user.get("id", ""),
                "username": user.get("username", ""),
                "enabled": user.get("enabled", True),
                "password_set": bool(user.get("password")),
            }
            for user in self.store.get("users")
        ]

    def add(self, username: str, password: str, enabled: bool = True) -> dict:
        require(valid_username(username), "用户名不能为空、不能含冒号且不超过 64 字符")
        require(valid_password(password), "密码不能为空、不能含控制字符且不超过 128 字符")
        users = self.store.get("users")
        require(not any(user.get("username") == username for user in users), "用户名已存在")
        user = {"id": uuid.uuid4().hex, "username": username.strip(), "password": password, "enabled": bool(enabled)}
        users.append(user)
        self.store.set("users", users)
        self.apply_config()
        return {"id": user["id"], "username": user["username"], "enabled": user["enabled"], "password_set": True}

    def update(self, user_id: str, patch: dict) -> dict:
        users = self.store.get("users")
        for index, user in enumerate(users):
            if user.get("id") != user_id:
                continue
            if "username" in patch:
                require(valid_username(patch["username"]), "用户名不合法")
                users[index]["username"] = patch["username"].strip()
            if "password" in patch and patch["password"]:
                require(valid_password(patch["password"]), "密码不合法")
                users[index]["password"] = patch["password"]
            if "enabled" in patch:
                users[index]["enabled"] = bool(patch["enabled"])
            self.store.set("users", users)
            self.apply_config()
            return {"id": user_id, "username": users[index]["username"],
                    "enabled": users[index]["enabled"], "password_set": True}
        raise ValidationError("用户不存在")

    def delete(self, user_id: str) -> None:
        users = [user for user in self.store.get("users") if user.get("id") != user_id]
        self.store.set("users", users)
        self.apply_config()

    def check_admin(self, password: str) -> bool:
        settings = self.store.get("settings")
        return verify_password(password, settings.get("admin_password_hash", ""))

    def set_admin_password(self, password: str) -> None:
        require(valid_password(password), "管理密码不合法")
        self.store.update("settings", {"admin_password_hash": hash_password(password)})
