"""Temporary slot locks: Redis when REDIS_URL is set, otherwise in memory."""
import socket
import threading
import time
from urllib.parse import urlparse


class MemoryLocks:
    def __init__(self):
        self._items = {}
        self._guard = threading.Lock()

    def acquire(self, key, owner, ttl):
        with self._guard:
            current = self._items.get(key)
            if current and current[1] > time.time() and current[0] != owner:
                return False
            self._items[key] = (owner, time.time() + ttl)
            return True

    def owner(self, key):
        with self._guard:
            current = self._items.get(key)
            return current[0] if current and current[1] > time.time() else None

    def release(self, key, owner):
        with self._guard:
            if self._items.get(key, (None,))[0] == owner:
                del self._items[key]


class RedisLocks:
    """Minimal Redis client (RESP protocol) for the three commands we need."""

    RELEASE = ("if redis.call('get',KEYS[1])==ARGV[1] then "
               "return redis.call('del',KEYS[1]) else return 0 end")

    def __init__(self, url):
        parsed = urlparse(url)
        self.address = (parsed.hostname or "localhost", parsed.port or 6379)
        self.password = parsed.password

    def _command(self, *args):
        with socket.create_connection(self.address, timeout=5) as sock:
            stream = sock.makefile("rb")
            if self.password:
                self._send(sock, "AUTH", self.password)
                self._read(stream)
            self._send(sock, *args)
            return self._read(stream)

    @staticmethod
    def _send(sock, *args):
        payload = [f"*{len(args)}\r\n".encode()]
        for arg in args:
            raw = str(arg).encode()
            payload.append(b"$%d\r\n%s\r\n" % (len(raw), raw))
        sock.sendall(b"".join(payload))

    @staticmethod
    def _read(stream):
        line = stream.readline().rstrip(b"\r\n")
        kind, rest = line[:1], line[1:]
        if kind == b"+":
            return rest.decode()
        if kind == b":":
            return int(rest)
        if kind == b"$":
            size = int(rest)
            return None if size < 0 else stream.read(size + 2)[:-2].decode()
        raise RuntimeError(f"Redis error: {line!r}")

    def acquire(self, key, owner, ttl):
        if self._command("SET", key, owner, "NX", "EX", ttl) == "OK":
            return True
        if self.owner(key) == owner:
            self._command("EXPIRE", key, ttl)
            return True
        return False

    def owner(self, key):
        return self._command("GET", key)

    def release(self, key, owner):
        self._command("EVAL", self.RELEASE, 1, key, owner)


def make_locks(redis_url):
    return RedisLocks(redis_url) if redis_url else MemoryLocks()
