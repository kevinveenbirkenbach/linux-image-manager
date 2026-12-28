import sys

request = sys.stdin.buffer.read()
path = request.split(b"\r\n", 1)[0].split()[1]
body = b"answer " + path
sys.stdout.buffer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
