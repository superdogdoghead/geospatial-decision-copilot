"""Deny Python socket operations in local regression and inherited Python children."""
import os
import socket
import sys

os.environ["PROJ_NETWORK"] = "OFF"
os.environ["PLANNER_SOCKET_AUDIT"] = "active"

_DENIED = {
    "socket.bind", "socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex",
    "socket.gethostbyaddr", "socket.getnameinfo", "socket.sendto", "socket.sendmsg",
}


_WINDOWS_SOCKETPAIR = getattr(socket.socketpair, "__code__", None) if sys.platform == "win32" else None


def deny_network(event, args):
    if event not in _DENIED:
        return
    # CPython's Windows socketpair uses a loopback bind/connect to construct its
    # internal wakeup pipe. No application's direct loopback connection is allowed.
    if (_WINDOWS_SOCKETPAIR is not None and event in {"socket.bind", "socket.connect"}
            and sys._getframe(1).f_code is _WINDOWS_SOCKETPAIR
            and isinstance(args[1], tuple) and args[1][0] in {"127.0.0.1", "::1"}):
        return
    raise PermissionError(f"Offline test guard blocked {event}")


sys.addaudithook(deny_network)
