from functools import wraps

from flask import g, request

from server.rules import require


def auth(*roles):
    def decorator(view):
        @wraps(view)
        def checked(*args, **kwargs):
            require(g.user is not None, "请先登录", 401)
            require(not roles or g.user["role"] in roles, "当前角色不能执行此操作", 403)
            return view(*args, **kwargs)
        return checked
    return decorator


def body():
    data = request.get_json(silent=True)
    require(isinstance(data, dict), "请求格式无效")
    return data
