"""Run a command under a pty; answer prompts (substring -> reply) as they appear; exit with the child."""
import os, pty, sys, select, json

answers = json.loads(sys.argv[1])          # [["prompt substring", "reply"], ...] answered once each, in order seen
cmd = sys.argv[2:]
pid, fd = pty.fork()
if pid == 0:
    os.execvp(cmd[0], cmd)
buf, pending = b'', list(answers)
while True:
    try:
        r, _, _ = select.select([fd], [], [], 1)
    except InterruptedError:
        continue
    if fd in r:
        try:
            data = os.read(fd, 4096)
        except OSError:
            break
        if not data:
            break
        sys.stdout.buffer.write(data); sys.stdout.flush()
        buf = (buf + data)[-4000:]
        for item in list(pending):
            if item[0].encode() in buf:
                os.write(fd, (item[1] + '\n').encode())
                pending.remove(item)
                buf = b''
_, status = os.waitpid(pid, 0)
code = os.waitstatus_to_exitcode(status)
print(f'\n=== PTYRUN EXIT {code} ===', flush=True)
sys.exit(code)
