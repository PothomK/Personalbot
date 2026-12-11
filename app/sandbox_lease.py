import subprocess
import sys
import uuid

if __name__ == "__main__":
    if sys.stdin.buffer.read(1) != b"1":
        subprocess.run([sys.argv[1], "stop", "--id", str(uuid.UUID(sys.argv[2]))],
                       timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
